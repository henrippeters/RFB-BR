"""Coleta textos da consulta externa do SIJUT. Execute depois de atualizar_indice.py."""
import argparse
import re
from collections import Counter, defaultdict
import os
import subprocess
import datetime as dt
import gzip
import hashlib
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = "https://normasinternet2.receita.fazenda.gov.br/api/consulta-externa/ato"
TODAY = dt.date.today().isoformat()

def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)

class AttachmentOnly(ValueError):
    def __init__(self, url, raw, doc, attachments):
        super().__init__("Sem segmentos de texto na resposta")
        self.payload = url, raw, doc, attachments


def fetch_document(ident, view):
    url = f"{BASE}/{ident}/visao/{view}"
    if os.getenv("GITHUB_ACTIONS") == "true" and __name__ == "__main__":
        # Limite global, inclusive se o DNS retornar vários endereços.
        try:
            req = subprocess.run(["curl","-q","--silent","--show-error","--proto","=https",
                                  "--connect-timeout","12","--max-time","45","-w","%{http_code}",url],
                                 capture_output=True,timeout=50)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("SIJUT timed out") from exc
        if req.returncode == 28:
            raise TimeoutError("SIJUT timed out")
        if req.returncode:
            raise OSError("SIJUT curl "+str(req.returncode))
        raw, code = req.stdout[:-3], int(req.stdout[-3:])
        if code != 200:
            raise urllib.error.HTTPError(url,code,"SIJUT",{},None)
    else:
        with urllib.request.urlopen(url, timeout=30) as response:
            raw = response.read()
    doc = json.loads(raw)
    if doc.get("idAto") != ident or not doc.get("internet") or not doc.get("publicado"):
        raise ValueError("Identidade ou disponibilidade publica divergente")
    if not any(str(segment.get("textoIntegra") or "").strip() for segment in doc.get("outrosSegmentos", []) if not segment.get("omitir")):
        attachments = []
        for segment in doc.get("outrosSegmentos", []):
            info = segment.get("arquivoBinario") or {}
            if not segment.get("omitir") and segment.get("idAto") == ident and info.get("idArquivoBinario"):
                attachments.append(info)
        if attachments:
            raise AttachmentOnly(url, raw, doc, attachments)
        raise ValueError("Sem segmentos de texto na resposta")
    return url, raw, doc


def archive_attachments(row, view, preferred, err):
    url, raw, doc, attachments = err.payload
    ident = int(row["idAto"])
    folder = ROOT / "textos" / str(int(row["anoAto"])) / f"{ident}-anexos"
    files = {}
    for info in attachments:
        number = int(info["idArquivoBinario"])
        if number in files:
            continue
        source = f"{BASE}/{ident}/anexo/{number}"
        with urllib.request.urlopen(source, timeout=30) as response:
            data = response.read()
            mime = response.headers.get_content_type()
        name = info.get("nomeArquivoBinario") or ""
        if data.startswith(b"%PDF-") and b"%%EOF" in data[-2048:]:
            suffix, stored = ".pdf", data
        elif (name.lower().endswith((".html", ".htm")) and mime == "text/html"
              and b"<html" in data[:4096].lower() and b"</html>" in data.lower()):
            suffix, stored = ".html.gz", gzip.compress(data, mtime=0)
        elif (name.lower().endswith(".doc") and data.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
              and "WordDocument".encode("utf-16le") in data
              and any(t.encode("utf-16le") in data for t in ("0Table", "1Table"))):
            suffix, stored = ".doc", data
        else:
            raise ValueError("Anexo exige conferência de formato")
        digest = hashlib.sha256(data).hexdigest()
        path = folder / f"{number}-{digest}{suffix}"
        save(path, stored)
        files[number] = dict(fonte=source, nome=name, sha256=digest, arquivo=path.relative_to(ROOT).as_posix())
    raw_hash = hashlib.sha256(raw).hexdigest()
    save(folder / f"{view}-{raw_hash}.json.gz", gzip.compress(raw, mtime=0))
    return dict(consulta_anexos=TODAY, fonte_anexos=url, visao_anexos=view,
                visao_preferida=preferred, sha256_ficha_anexos=raw_hash, anexos_pdf=[v for v in files.values() if v['arquivo'].endswith('.pdf')],
                anexos_doc=[v for v in files.values() if v['arquivo'].endswith('.doc')],
                anexos_html=[v for v in files.values() if v['arquivo'].endswith('.html.gz')])


def collect(row, previous):
    ident = int(row["idAto"])
    preferred = "vigente" if str(row.get("vigente")) == "1" else "original"
    view = preferred
    try:
        url, raw, doc = fetch_document(ident, view)
    except AttachmentOnly as err:
        return archive_attachments(row, view, preferred, err)
    except (urllib.error.HTTPError, ValueError) as err:
        fallback = (isinstance(err, urllib.error.HTTPError) and err.code == 406
                    or str(err) == "Sem segmentos de texto na resposta")
        if not fallback or preferred != "vigente" or previous.get("visao") == "vigente":
            raise
        view = "original"
        try:
            url, raw, doc = fetch_document(ident, view)
        except AttachmentOnly as err:
            return archive_attachments(row, view, preferred, err)
    folder = ROOT / "textos" / str(int(row["anoAto"]))
    save(folder / f"{ident}.json.gz", gzip.compress(raw, mtime=0))
    heading = doc.get("epigrafeCompleta") or str(ident)
    lines = [f"# {heading}", "", f"[Consulta oficial]({row['urlVisualizacao']})",
             "", f"Visão solicitada ao SIJUT: {view}. Consulta em {TODAY}.",
             "", "Os segmentos abaixo seguem a ordem da resposta oficial. O JSON ao lado preserva as anotações, o histórico e as referências a anexos.", ""]
    for segment in [*doc.get("ementas", []), *doc["outrosSegmentos"]]:
        value = segment.get("textoIntegra")
        if segment.get("omitir") or not value:
            continue
        # Texto literal dentro de blocos recuados preserva a marcacao oficial sem executar HTML.
        if segment.get("tachado"):
            lines.extend(["Segmento tachado na fonte.", ""])
        lines.extend(["    " + line for line in value.splitlines()] + [""])
    save(folder / f"{ident}.md", "\n".join(lines).encode())
    return dict(consulta=TODAY, fonte=url, sha256=hashlib.sha256(raw).hexdigest(),
                integridade_informada=doc.get("integro"), visao=view, visao_preferida=preferred)

TEMAS = {
    "IRPF": r"\birpf\b|imposto sobre a renda (?:da|das) pessoas? físicas?",
    "IRPJ": r"\birpj\b|imposto sobre a renda (?:da|das) pessoas? jurídicas?",
    "CSLL": r"\bcsll\b|contribuição social sobre o lucro líquido",
    "IBS": r"\bibs\b|imposto sobre bens e serviços",
    "CBS": r"\bcbs\b|contribuição sobre bens e serviços",
    "IS": r"imposto seletivo|\bIS\b(?=\s*[,;.)])",
    "split payment": r"split payment|recolhimento na liquidação financeira",
}

def temas(row):
    texto = row.get("ementa") or ""
    return [nome for nome,regex in TEMAS.items() if re.search(regex,texto,re.I)]

def cobertura_series(rows, state):
    series,topicos = defaultdict(Counter),defaultdict(Counter)
    for ident,row in rows.items():
        meta = state.get(ident,{})
        classe = ("segmentado" if meta.get("sha256") else "somente_anexo_sijut"
                  if any(meta.get("anexos_"+ext) for ext in ("pdf","doc","html")) else "sem_texto_sijut")
        series[row["tipoAto"]["siglaTipoAto"] or "sem_sigla"][classe] += 1
        for tema in temas(row):
            topicos[tema][classe] += 1
    assert sum(sum(v.values()) for v in series.values()) == len(rows)
    return dict(series=series, temas_por_ementa=topicos,
                criterio="Temas por ementa podem se sobrepor. Para páginas DOU e pendências efetivas consultar auditoria/temporal/integridade.json.")

def intercalar_reconsultas(fila, reconsultas, limite):
    """Reserva até 5% do lote para pendências elegíveis, sem repetir itens."""
    if limite <= 0:
        return []
    reserva = reconsultas[:max(1, limite // 20)]
    usados = set(reserva)
    return (reserva + [key for key in fila if key not in usados])[:limite]

def revisar_lote(rows, state, report):
    priority = {}
    for proof in report.get("atos", []):
        key = str(proof["id"])
        if key not in rows:
            continue
        meta = state.get(key, {})
        if (meta.get("revisao_documental") or "") >= report["consulta"]:
            continue
        if proof.get("campos_distintos") and meta.get("sha256") == proof["sha256_acervo"]:
            priority[key] = proof
        if proof.get("anexos_externos"):
            priority[key] = proof
    return priority


def anexos_conferidos(row, proof):
    ident = int(row["idAto"])
    files = []
    for part in proof.get("anexos_externos", []):
        num = int(part["id"])
        url = f"{BASE}/{ident}/anexo/{num}"
        if part["url"] != url:
            raise ValueError("Vínculo de anexo divergente")
        path = ROOT / "textos" / str(int(row["anoAto"])) / f"{ident}-anexos" / f"{num}-{part['sha256'][:16]}.pdf"
        with urllib.request.urlopen(url, timeout=30) as response:
            data = response.read()
        if not data.startswith(b"%PDF-") or hashlib.sha256(data).hexdigest() != part["sha256"]:
            raise ValueError("Anexo alterado desde a conferência")
        save(path, data)
        files.append(dict(arquivo=path.relative_to(ROOT).as_posix(), fonte=url, sha256=part["sha256"]))
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limite", default=150, type=int)
    args = parser.parse_args()
    state_path = ROOT / "coleta-textos.json"
    state = json.loads(state_path.read_bytes()) if state_path.exists() else {}
    rows = {}
    for file in (ROOT / "indice").glob("*.jsonl"):
        for line in file.open(encoding="utf8"):
            row = json.loads(line)
            rows[str(row["idAto"])] = row
    if not rows:
        raise SystemExit("Indice ausente")
    priority_docs = {}
    review_dates = {}
    for report_path in sorted((ROOT / "auditoria/efeitos").glob("*/reconciliacao.json")):
        report = json.loads(report_path.read_bytes())
        if not report.get("consulta") or not isinstance(report.get("atos"), list):
            continue
        batch = revisar_lote(rows, state, report)
        priority_docs.update(batch)
        review_dates.update(dict.fromkeys(batch, report["consulta"]))
    def priority(key):
        meta = state.get(key, {})
        row = rows[key]
        text = (row["ementa"] or "").casefold()
        topic = bool(temas(row)) or "reforma tributária" in text or "imposto sobre a renda" in text
        code = row["tipoAto"]["siglaTipoAto"]
        return (meta.get("tentativa", ""), key not in ("57670","81268"), not topic, code not in ("IN","Ato Conj.","Res."), -int(row["anoAto"] or 0), -int(key))
    ok = 0
    blocked = None
    def attempt(key):
        try:
            extra = anexos_conferidos(rows[key], priority_docs.get(key, {}))
            record = collect(rows[key], state.get(key, {}))
            if key in priority_docs:
                record["revisao_documental"] = review_dates[key]
                if extra:
                    record["pdfs_complementares"] = extra
            return record, None
        except (ValueError, OSError) as err:
            return None, err

    eligible = sorted((key for key in rows if state.get(key, {}).get("tentativa") != TODAY), key=priority)
    retries = [key for key in eligible if state.get(key, {}).get("erro")]
    # Primeiro percurso da recuperação. Reconsulta erros transitórios e 406 antes dos sem corpo.
    recovery = sorted((key for key in rows if state.get(key, {}).get("erro")
                       and not state[key].get("sha256") and (not state[key].get("recuperacao_v2")
                       or (state[key]["erro"] == "Anexo exige conferência de formato" and not state[key].get("revisao_formato_doc")))),
                      key=lambda key: (state[key]["erro"] == "Sem segmentos de texto na resposta", priority(key)))
    if recovery:
        new = [key for key in eligible if key not in state]
        keys = list(dict.fromkeys(new[:max(1, args.limite // 10)] + recovery))[:args.limite]
    else:
        keys = intercalar_reconsultas(eligible, retries, args.limite)
    reabrir = [k for k in rows if state.get(k,{}).get("tentativa")==TODAY
               and "timed out" in state[k].get("erro","").lower()
               and state[k].get("reteste_timeout")!=TODAY]
    # Preservar espaço para reconsultas antigas e antecipar até 10% para ementas prioritárias.
    foco = [k for k in eligible if state.get(k,{}).get("sha256") and temas(rows[k])][:args.limite//10]
    novos = [k for k in eligible if k not in state]
    keys = list(dict.fromkeys([*novos, *priority_docs, *reabrir[:12], *foco, *keys]))[:args.limite]
    recovery_keys = set(recovery)
    if not keys:
        print("Fila do dia concluída.")
        return
    # Concluir chamadas em voo e publicar antes que um lote lento consuma a janela.
    deadline = time.monotonic() + 900
    processed = set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        queue = iter(keys)
        pending = {}
        def submit_next():
            if (pending or processed) and time.monotonic() >= deadline:
                return
            key = next(queue, None)
            if key is not None:
                pending[pool.submit(attempt, key)] = key
                time.sleep(0.10)

        for _ in range(4):
            submit_next()
        while pending:
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for task in finished:
                key = pending.pop(task)
                record, err = task.result()
                processed.add(key)
                meta = state.setdefault(key, {})
                if key in reabrir:
                    meta["reteste_timeout"] = TODAY
                if key in recovery_keys:
                    meta["recuperacao_v2"] = TODAY
                    if meta.get("erro") == "Anexo exige conferência de formato":
                        meta["revisao_formato_doc"] = TODAY
                meta["tentativa"] = TODAY
                if err is None:
                    meta.update(record)
                    meta.pop("erro", None)
                    ok += 1
                else:
                    meta["erro"] = str(err)
                    if getattr(err, "code", None) in (403, 429, 503):
                        blocked = str(err)
            if not ok and len(processed)>=8 and all("timed out" in state[k].get("erro","").lower() for k in processed):
                blocked = "Oito ou mais consultas consecutivas sem conexão com o SIJUT"
            if not blocked:
                for _ in finished:
                    submit_next()
    save(state_path, (json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode())
    active = [state.get(key, {}) for key in rows]
    with_hash = sum(bool(item.get("sha256")) for item in active)
    coverage = {
        "distribuicao": cobertura_series(rows, state),
        "recuperacoes_pendentes_v2": sum(bool(i.get("erro")) and not i.get("sha256") and not i.get("recuperacao_v2") for i in active),
        "originais_com_visao_preferida_vigente": sum(i.get("visao") == "original" and i.get("visao_preferida") == "vigente" for i in active),
        "sem_segmentos_com_pdf_oficial_arquivado": sum(bool(i.get("anexos_pdf")) and not i.get("sha256") for i in active),
        "sem_segmentos_apenas_com_doc_arquivado": sum(bool(i.get("anexos_doc")) and not (i.get("anexos_pdf") or i.get("anexos_html") or i.get("sha256")) for i in active),
        "sem_segmentos_apenas_com_html_arquivado": sum(bool(i.get("anexos_html")) and not i.get("anexos_pdf") and not i.get("sha256") for i in active),
        "consulta": TODAY,
        "atos_no_indice": len(rows),
        "respostas_com_segmentos_e_hash": with_hash,
        "sem_resposta_arquivada": len(rows) - with_hash,
        "ultima_tentativa_com_erro": sum(bool(item.get("erro")) for item in active),
        "interrupcao_da_fonte": blocked,
    }
    save(ROOT / "cobertura-textos.json", (json.dumps(coverage, indent=2) + "\n").encode())
    print(f"{ok} respostas arquivadas, {len(processed)} tentativas e {len(keys)-len(processed)} itens não iniciados no lote.")
    if not blocked and len(processed) < len(keys):
        print("Janela de 15 minutos encerrada. Itens sem tentativa permanecem elegíveis.")
    if blocked: raise SystemExit('Lote interrompido pela fonte: ' + blocked)
    if not ok and not all(state[key].get("erro") == "Sem segmentos de texto na resposta" for key in processed):
        raise SystemExit("Nenhum texto obtido. Conferir o relatorio de falhas.")
if __name__ == "__main__":
    main()
