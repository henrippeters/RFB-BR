"""Inventaria evidência temporal por ID no índice público do SIJUT."""
import datetime as dt
import gzip
import re
import faulthandler
import hashlib
import json
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

from atualizar_textos import BASE, AttachmentOnly, fetch_document

OUT = Path("auditoria/temporal")
DAY = dt.datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()


def preferred(ident):
    _, result = consultar(ident)
    if result["resultado"] == "sem_resposta_util" and result.get("http") in (None, 408, 500, 502, 503, 504):
        import time
        time.sleep(3)
        _, retry = consultar(ident)
        retry["primeira_falha"] = result
        return ident, retry
    return ident, result


def consultar(ident):
    try:
        url, raw, doc = fetch_document(int(ident), "vigente")
    except AttachmentOnly as exc:
        url, raw, doc, _ = exc.payload
        status = "ficha_com_anexos"
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            message = json.loads(body).get("message")
        except (ValueError, AttributeError):
            message = None
        status = "sem_resposta_util"
        if exc.code == 406 and isinstance(message, str) and "consulte a visão original" in message.casefold():
            status = "sijut_indica_original"
        return ident, dict(resultado=status, detalhe=message or str(exc), http=exc.code,
                           sha256_resposta_http=hashlib.sha256(body).hexdigest())
    except (OSError, ValueError) as exc:
        return ident, dict(resultado="sem_resposta_util", detalhe=str(exc),
                           http=getattr(exc, "code", None))
    else:
        status = "resposta_com_segmentos"
    sha = hashlib.sha256(raw).hexdigest()
    arquivo = OUT / "respostas" / (sha + ".json.gz")
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_bytes(gzip.compress(raw, mtime=0))
    return ident, dict(resultado=status, visao_retornada=doc.get("visao"), fonte=url,
                       arquivo=str(arquivo), sha256=sha)


def ler_original(url, registro, limite):
    """Uma única repetição em caso de falha de transporte transitória."""
    import time
    for tentativa in range(2):
        try:
            with urllib.request.urlopen(url, timeout=limite) as response:
                return response.read()
        except OSError as exc:
            code = getattr(exc, "code", None)
            if tentativa or code not in (None, 408, 500, 502, 503, 504):
                raise
            registro["primeira_falha_original"] = str(exc)
            time.sleep(3)


def conferir_ficha(ident, rec, row):
    # Uma ficha com ementa permite comparar o cadastro mesmo sem o corpo da decisão.
    url = f"{BASE}/{ident}/visao/original"
    try:
        raw = ler_original(url, rec, 12)
        doc = json.loads(raw)
        if str(doc["idAto"]) != ident or not doc.get("internet") or not doc.get("publicado"):
            raise ValueError("Ficha pública divergente")
        inicio = doc.get("dataVigenciaInicio")
        if inicio:
            dt.date.fromisoformat(inicio)
    except (OSError, KeyError, ValueError) as exc:
        rec["falha_reconsulta"] = str(exc)
        return None
    sha = hashlib.sha256(raw).hexdigest()
    path = OUT / "fichas" / (sha + ".json.gz")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(raw, mtime=0))
    flag = doc.get("vigente")
    rec["reconsulta"] = dict(fonte=url, arquivo=str(path), sha256=sha, consulta=DAY,
                             inicio=inicio, marcador=flag, publicacao=doc.get("dataPublicacao"),
                             historico=doc.get("historico"), visao=doc.get("visao"))
    idx = str(row.get("vigente"))
    if idx not in {"0", "1"} or not isinstance(flag, bool) or not inicio:
        return "dados_cadastrais_incompletos"
    if flag != (idx == "1"):
        return "marcador_divergente_entre_coletas"
    return "cadastro_reconciliado_em_reconsulta"


def verificar_remissoes(state):
    # Comparar original com original. Preservar em separado a versão local.
    lote = json.loads(Path("auditoria/2026-12-17/integridade-202.json").read_bytes())
    prioridades = json.loads(Path("auditoria/efeitos/prioridade-orgao-2026-12-22.json").read_bytes())["destinos"]
    def verificar(item):
        dest = item["id_para_consulta"]
        ref = next(x for x in item["referencias"] if x["id"] == dest)
        local = state.get(str(dest), {}).get("sha256")
        url = f"{BASE}/{int(dest)}/visao/original"
        rec = dict(id=item["id"], destino=dest, fonte=url, consulta=DAY,
                   sha256_local_destino=local, sha256_original_esperado=ref["sha256"])
        if state.get(str(item["id"]), {}).get("sha256") != item["sha256"]:
            return dict(rec, resultado="origem_alterada")
        if local == ref["sha256"]:
            return dict(rec, resultado="hash_local_coincidente")
        try:
            raw = ler_original(url, rec, 12)
            doc = json.loads(raw)
            sha = hashlib.sha256(raw).hexdigest()
            ok = (doc.get("idAto") == dest and doc.get("internet") and doc.get("publicado")
                  and doc.get("outrosSegmentos") and sha == ref["sha256"])
            # Comparar em memória com o valor cadastral documentado. Nunca alterar a fonte.
            par = prioridades.get(str(dest))
            if (not ok and par and par["anterior"] == ref["sha256"] and doc.get("idAto")==dest
                    and doc.get("internet") and doc.get("publicado") and doc.get("outrosSegmentos")):
                orgaos = (doc.get("epigrafe") or {}).get("orgaos") or []
                valor = orgaos[0].get("prioridadeOrgao") if orgaos else None
                pattern = rb'("prioridadeOrgao"\s*:\s*)([0-9]+)(?=\s*[,}])'
                if type(valor) is int and type(par["de"]) is int:
                    for match in re.finditer(pattern,raw):
                        if int(match[2]) != valor:
                            continue
                        anterior = raw[:match.start(2)]+str(par["de"]).encode()+raw[match.end(2):]
                        if hashlib.sha256(anterior).hexdigest()!=ref["sha256"]:
                            continue
                        esperado = json.loads(anterior)
                        if esperado["epigrafe"]["orgaos"][0]["prioridadeOrgao"] != par["de"]:
                            continue
                        esperado["epigrafe"]["orgaos"][0]["prioridadeOrgao"] = valor
                        if esperado == doc:
                            return dict(rec, sha256_reconsulta=sha, resultado="somente_prioridade_orgao",
                                        campo="/epigrafe/orgaos/0/prioridadeOrgao", antes=par["de"], agora=valor)
            return dict(rec, sha256_reconsulta=sha, resultado="original_confirmado" if ok else "revisar_destino")
        except (OSError, ValueError, AttributeError) as exc:
            return dict(rec, resultado="falha_consulta", erro=str(exc))
    with ThreadPoolExecutor(max_workers=2) as pool:
        itens = [x for x in lote["fichas"] if "id_para_consulta" in x]
        rows = []
        for row in pool.map(verificar, itens):
            rows.append(row)
            if len(rows) % 25 == 0 or len(rows) == len(itens):
                print(f"Remissões: {len(rows)}/{len(itens)}", flush=True)
    report = dict(totais=Counter(x["resultado"] for x in rows), fichas=rows,
                  alcance="Identidade do original referenciado. Conferir separadamente alterações e efeitos da versão local.")
    (OUT / "remissoes.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def main():
    faulthandler.dump_traceback_later(600, repeat=True)
    print("Iniciando validação temporal", DAY, flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    state = json.loads(Path("coleta-textos.json").read_bytes())
    cobertura = json.loads(Path("cobertura.json").read_bytes())
    if cobertura["diferenca"] or cobertura["consulta"] != DAY:
        raise ValueError("O índice reconciliado precisa estar atualizado para a data de corte.")
    seen = set()
    counts = Counter()
    flags = Counter()
    exceptions = {}
    by_year = {}
    divergencias = []
    fichas_dou = {item["id"]: item for item in json.loads(
        Path("auditoria/dou/conferencia-25.json").read_bytes())["fichas"]}
    for path in sorted(Path("indice").glob("*.jsonl")):
        print("Abrindo", path.stem, flush=True)
        lines = []
        for line in path.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            ident = str(row["idAto"])
            if ident in seen:
                raise ValueError("ID duplicado: " + ident)
            seen.add(ident)
            meta = state.get(ident, {})
            rec = dict(id=int(ident), indice_vigente=row.get("vigente"), publicacao_indice=row.get("dataPublicacao"),
                       consulta_indice=cobertura["consulta"], fonte_indice=row.get("urlVisualizacao"),
                       consulta_texto=meta.get("consulta") or meta.get("consulta_anexos"))
            folder = Path("textos") / str(int(row["anoAto"]))
            raw_path = folder / (ident + ".json.gz")
            digest = meta.get("sha256")
            if not digest and meta.get("sha256_ficha_anexos"):
                digest = meta["sha256_ficha_anexos"]
                raw_path = folder / (ident + "-anexos") / (meta["visao_anexos"] + "-" + digest + ".json.gz")
            status = "sem_ficha_json_arquivada"
            if digest:
                raw = gzip.decompress(raw_path.read_bytes())
                doc = json.loads(raw)
                if str(doc["idAto"]) != ident or hashlib.sha256(raw).hexdigest() != digest:
                    raise ValueError("Resposta divergente: " + ident)
                start = doc.get("dataVigenciaInicio")
                hist = doc.get("historico") or []
                flag = doc.get("vigente")
                status = "marcador_e_inicio_disponiveis" if isinstance(flag, bool) and start and str(row.get("vigente")) in {"0", "1"} else "dados_cadastrais_incompletos"
                if start:
                    dt.date.fromisoformat(start)
                idx = str(row.get("vigente"))
                if idx in {"0", "1"} and isinstance(flag, bool) and flag != (idx == "1"):
                    status = "marcador_divergente_entre_coletas"
                rec.update(sha256=digest, arquivo=str(raw_path), visao_solicitada=meta.get("visao") or meta.get("visao_anexos"),
                           visao_retornada=doc.get("visao"), inicio=start, vigente_na_ficha=flag,
                           publicacao_ficha=doc.get("dataPublicacao"), historico=hist)
            if status != "marcador_e_inicio_disponiveis":
                rec["situacao_antes_da_reconsulta"] = status
                print("Conferindo ficha", ident, flush=True)
                status = conferir_ficha(ident, rec, row) or status
                if rec.get("falha_reconsulta"):
                    print("::warning::Falha cadastral "+ident, flush=True)
            rec["cobertura_cadastral"] = status
            if status not in {"marcador_e_inicio_disponiveis", "cadastro_reconciliado_em_reconsulta"}:
                dou = fichas_dou.get(int(ident), {})
                divergencias.append(dict(id=int(ident), situacao=status, indice=row.get("vigente"),
                                         ficha=rec.get("reconsulta", {}).get("marcador", rec.get("vigente_na_ficha")), fonte=rec["fonte_indice"],
                                         evidencia_dou=dou.get("situacao"), consulta=DAY))
            counts[status] += 1
            flags[str(rec["indice_vigente"])] += 1
            if digest and meta.get("visao") == "original" and meta.get("visao_preferida") == "vigente":
                exceptions[ident] = dict(id=int(ident), data_consulta=DAY, sha256_original=digest,
                                         inicio=rec.get("inicio"), marcador=rec.get("vigente_na_ficha"),
                                         arquivo_original=rec["arquivo"], fonte_original=meta.get("fonte"),
                                         visao_arquivada=doc.get("visao"), exclusiva=doc.get("ehVisaoExclusiva"),
                                         integro_sijut=doc.get("integro"), eventos=len(hist),
                                         cobertura_cadastral=status,
                                         fonte_preferida=f"https://normasinternet2.receita.fazenda.gov.br/api/consulta-externa/ato/{ident}/visao/vigente")
            lines.append(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
        by_year[path.stem] = len(lines)
        print(f"Índice {path.stem}: {len(seen)} atos examinados", flush=True)
        (OUT / (path.stem + ".jsonl.gz")).write_bytes(gzip.compress(("\n".join(lines) + "\n").encode(), mtime=0))
    if len(seen) != cobertura["registros_unicos"] or len(seen) != cobertura["total_consulta"]:
        raise ValueError("Cobertura incompleta")
    # Limitar pendências simultâneas e impedir que o pool continue a submeter
    # centenas de consultas quando o serviço está indisponível.
    fila = sorted(exceptions, key=int)
    falhas = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        def lotes():
            for offset in range(0, len(fila), 12):
                print("SIJUT, início do lote", offset+1, flush=True)
                yield from pool.map(preferred, fila[offset:offset+12])
        for pos, (ident, res) in enumerate(lotes(), 1):
            falhas = falhas+1 if res["resultado"]=="sem_resposta_util" else 0
            if falhas >= 12:
                raise RuntimeError("SIJUT sem resposta útil em 12 consultas consecutivas. Corte anterior preservado.")
            if pos % 50 == 0 or pos == len(exceptions):
                print(f"Reconsultas SIJUT: {pos}/{len(exceptions)}", flush=True)
            item = exceptions[ident]
            item.update(res)
            if res["resultado"] == "sijut_indica_original" and item["exclusiva"] is True:
                item["resultado"] = "original_exclusivo_confirmado"
    (OUT / "pendencias-cadastrais.json").write_text(
        json.dumps(divergencias, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    (OUT / "excecoes.jsonl").write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in exceptions.values()), encoding="utf8")
    resumo = dict(data_corte=DAY, total=len(seen), por_arquivo=by_year, cobertura_cadastral=counts,
                  marcador_do_indice=flags, excecoes=len(exceptions),
                  resultados_reconsulta=Counter(i["resultado"] for i in exceptions.values()),
                  visoes_arquivadas=Counter(i["visao_arquivada"] for i in exceptions.values()),
                  com_historico=sum(i["eventos"] > 0 for i in exceptions.values()),
                  integridade_sijut=Counter(str(i["integro_sijut"]) for i in exceptions.values()),
                  respostas_http=Counter(str(i["http"]) for i in exceptions.values() if i.get("http")),
                  alcance="Metadados das respostas arquivadas e do índice consultado no corte. Efeitos por dispositivo e redações históricas exigem conferência própria.")
    (OUT / "cobertura.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print("Verificando remissões", flush=True)
    verificar_remissoes(state)
    print(json.dumps(resumo, ensure_ascii=False))
    faulthandler.cancel_dump_traceback_later()


if __name__ == "__main__":
    main()
