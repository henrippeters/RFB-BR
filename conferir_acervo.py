"""Confere as cópias locais do índice SIJUT e contabiliza os PDFs por ato."""
import gzip
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def verificar():
    state = json.loads((ROOT / "coleta-textos.json").read_bytes())
    index = {}
    for path in (ROOT / "indice").glob("*.jsonl"):
        with path.open(encoding="utf8") as lines:
            for line in lines:
                row = json.loads(line)
                ident = str(row["idAto"])
                if ident in index:
                    raise ValueError(f"Identificador duplicado no índice: {ident}")
                index[ident] = row
    coverage = json.loads((ROOT / "cobertura.json").read_bytes())
    if not index or coverage["diferenca"] != 0:
        raise ValueError("Índice vazio ou com diferença frente ao SIJUT")
    pdf, textos, pendentes, erros = set(), set(), [], []
    arquivos_pdf = 0
    for ident, row in index.items():
        meta = state.get(ident, {})
        pasta = ROOT / "textos" / str(int(row["anoAto"]))
        try:
            if meta.get("sha256"):
                raw = gzip.decompress((pasta / f"{ident}.json.gz").read_bytes())
                doc = json.loads(raw)
                if (hashlib.sha256(raw).hexdigest() != meta["sha256"] or
                        str(doc["idAto"]) != ident or not doc["publicado"] or not doc["internet"]):
                    raise ValueError("hash, identidade ou disponibilidade da redação")
                md = (pasta / f"{ident}.md").read_text(encoding="utf8").splitlines()
                esperado = []
                for seg in [*doc.get("ementas", []), *doc["outrosSegmentos"]]:
                    if not seg.get("omitir") and seg.get("textoIntegra"):
                        if seg.get("tachado"):
                            esperado.append("Segmento tachado na fonte.")
                        esperado.extend("    " + l for l in seg["textoIntegra"].splitlines())
                atual = [l for l in md if l.startswith("    ") or l == "Segmento tachado na fonte."]
                if atual != esperado:
                    raise ValueError("segmentos Markdown diferentes da fonte arquivada")
                textos.add(ident)
            anexos = [a for k in ("anexos_pdf", "anexos_html", "anexos_doc") for a in meta.get(k, [])]
            for anexo in anexos:
                path = ROOT / anexo["arquivo"]
                if path.parent != pasta / f"{ident}-anexos":
                    raise ValueError("pasta de anexo divergente")
                body = path.read_bytes()
                if path.suffix == ".gz":
                    body = gzip.decompress(body)
                if hashlib.sha256(body).hexdigest() != anexo["sha256"]:
                    raise ValueError("hash do anexo")
                if path.suffix == ".pdf":
                    if not body.startswith(b"%PDF-") or b"%%EOF" not in body[-2048:]:
                        raise ValueError("formato PDF")
                    pdf.add(ident)
                    arquivos_pdf += 1
            if ident not in textos and not anexos:
                pendentes.append(int(ident))
        except (OSError, ValueError, KeyError) as exc:
            erros.append([ident, str(exc)])
    fichas = json.loads((ROOT / "auditoria/dou/conferencia-25.json").read_bytes())["fichas"]
    pdf_dou, integra_dou = set(), set()
    for ficha in fichas:
        if not ficha.get("pagina_pdf"):
            continue
        ident = str(ficha["id"])
        raw = (ROOT / ficha["pagina_pdf"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != ficha["sha256"] or not raw.startswith(b"%PDF-"):
            raise ValueError("Página do DOU divergente: " + ident)
        if ident in index:
            if ficha.get("continuacao"):
                cont = ficha["continuacao"]
                if hashlib.sha256((ROOT / cont["arquivo"]).read_bytes()).hexdigest() != cont["sha256"]:
                    raise ValueError("Continuação do DOU divergente: " + ident)
            if ficha.get("transcricao"):
                transcricao = (ROOT / ficha["transcricao"]).read_text(encoding="utf8")
                if ficha["pagina_pdf"] not in transcricao or ficha["continuacao"]["arquivo"] not in transcricao:
                    raise ValueError("Transcrição sem as duas fontes: " + ident)
            pdf_dou.add(ident)
            if ficha["situacao"] == "inteiro_teor_conferido":
                integra_dou.add(ident)
    lote = ROOT / "auditoria/2026-12-17"
    suplementares = json.loads((lote / "anexos.json").read_bytes())
    for item in suplementares:
        path = ROOT / item["arquivo"]
        body = path.read_bytes()
        if len(body) != item["bytes"] or hashlib.sha256(body).hexdigest() != item["sha256"]:
            raise ValueError("Anexo suplementar divergente: " + str(path))
        ident = str(item["id"])
        if ident in index and path.suffix == ".pdf":
            if not body.startswith(b"%PDF-") or b"%%EOF" not in body[-2048:]:
                raise ValueError("PDF suplementar inválido: " + ident)
            pdf.add(ident)
            arquivos_pdf += 1

    revisoes = []
    remissoes = set()
    fichas = json.loads((lote / "integridade-202.json").read_bytes())["fichas"]
    for item in fichas:
        ident = str(item["id"])
        if ident not in index or state.get(ident, {}).get("sha256") != item["sha256"]:
            revisoes.append(item["id"])
            continue
        if "id_para_consulta" in item:
            remissoes.add(ident)
            destino = str(item["id_para_consulta"])
            referencia = next(r for r in item["referencias"] if str(r["id"]) == destino)
            if destino not in textos or state[destino].get("sha256") != referencia["sha256"]:
                revisoes.append(item["id"])

    return dict(anexos_suplementares_conferidos=len(suplementares),
                fichas_remissivas_no_lote_202=len(remissoes),
                reavaliar_lote_202=revisoes,
                atos_com_pdf_sijut_ou_pagina_dou=len(pdf | pdf_dou),
                atos_com_pagina_dou_no_lote=len(pdf_dou),
                pendentes_inteiro_teor=sorted(set(pendentes) - {int(i) for i in integra_dou}),
                atos_indexados=len(index), redacoes_conferidas=len(textos),
                atos_com_pdf=len(pdf), arquivos_pdf=arquivos_pdf,
                sem_corpo_ou_anexo=sorted(pendentes), erros=erros)


if __name__ == "__main__":
    resultado = verificar()
    resumo = json.dumps(resultado, ensure_ascii=False, indent=2)
    print(resumo[:6000])
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as f:
            f.write("### Integridade das cópias SIJUT\n\n```json\n" + resumo[:6000] + "\n```\n")
    if resultado["erros"]:
        raise SystemExit("Foram encontradas divergências nos arquivos arquivados")
