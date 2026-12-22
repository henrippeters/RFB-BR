"""Localiza candidatos a revisão temporal no corpo das redações arquivadas."""
import gzip
import hashlib
import html
import json
import re
from collections import Counter
from pathlib import Path

OUT = Path("auditoria/dispositivos")
RULES = {
    "vigencia": r"\b(?:vigor\b|vigência\b|vigorar[áã]?\b)",
    "efeitos": r"\b(?:efeitos?|eficácia|retroag\w+|retroativ\w+)\b",
    "revogacao": r"\b(?:revog\w+|repristin\w+|torn\w+ sem efeito)\b",
    "transicao": r"\b(?:transitóri\w+|transição|ressalvad\w+|exceto|convalidad\w+)\b",
    "prazo": r"\b(?:prazo\w*|prorrog\w+|a partir de|a contar de|até (?:o |a |[0-9])|\d+ (?:dias?|meses|anos?))",
}
RULES = {k: re.compile(v, re.I) for k, v in RULES.items()}
ARTICLE = re.compile(r'^\s*["“”‘’]*\s*Art(?:igo)?\.?\s*(\d+(?:\.\d{3})*(?:[º°o])?(?:-[A-Z]+)?)', re.I)
TAG = re.compile(r"<[^>]+>")

def scan(doc):
    article = None
    for pos, segment in enumerate(doc["outrosSegmentos"], 1):
        if segment.get("omitir"):
            continue
        raw = segment.get("textoIntegra") or ""
        body = " ".join(html.unescape(TAG.sub(" ", raw)).split())
        if not body:
            continue
        heading = ARTICLE.match(body)
        if heading and not segment.get("tachado"):
            article = heading[1]
        matches = [key for key, pattern in RULES.items() if pattern.search(body)]
        if matches:
            yield dict(posicao=pos, id_segmento=segment.get("idSegmento"),
                       artigo_indicativo=heading[1] if heading else article,
                       tachado=bool(segment.get("tachado")), sinais=matches,
                       sha256_texto_integra=hashlib.sha256(raw.encode()).hexdigest())

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    state = json.loads(Path("coleta-textos.json").read_bytes())
    index = json.loads(Path("cobertura.json").read_bytes())
    totals, categories, seen = Counter(), Counter(), set()
    for part in sorted(Path("indice").glob("*.jsonl")):
        lines = []
        for line in part.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            ident = str(row["idAto"])
            if ident in seen:
                raise ValueError("ID duplicado "+ident)
            seen.add(ident)
            meta = state.get(ident, {})
            sha = meta.get("sha256")
            if not sha:
                totals["sem_redacao_segmentada"] += 1
                continue
            path = Path("textos") / str(int(row["anoAto"])) / (str(int(ident))+".json.gz")
            raw = gzip.decompress(path.read_bytes())
            doc = json.loads(raw)
            if (hashlib.sha256(raw).hexdigest()!=sha or str(doc["idAto"])!=ident
                    or not doc.get("internet") or not doc.get("publicado")):
                raise ValueError("Identidade ou hash divergente "+ident)
            totals["redacoes_examinadas"] += 1
            hits = list(scan(doc))
            if not hits:
                totals["sem_sinal_textual"] += 1
                continue
            totals["atos_com_sinais"] += 1
            totals["segmentos_sinalizados"] += len(hits)
            for hit in hits:
                categories.update(hit["sinais"])
                totals["segmentos_tachados"] += int(hit["tachado"])
            record = dict(id=int(ident), arquivo=str(path), sha256=sha,
                          visao=doc.get("visao"), publicacao=doc.get("dataPublicacao"),
                          fonte=row.get("urlVisualizacao"), segmentos=hits)
            lines.append(json.dumps(record, ensure_ascii=False, separators=(",",":"))+"\n")
        (OUT/(part.stem+".jsonl.gz")).write_bytes(gzip.compress("".join(lines).encode(),compresslevel=5,mtime=0))
        print(part.stem, len(lines), flush=True)
    if index["diferenca"] or len(seen)!=index["registros_unicos"] or len(seen)!=index["total_consulta"] or not seen:
        raise ValueError("Corte incompleto")
    report = dict(corte_indice=index["consulta"], indexados=len(seen), totais=totals,
                  sinais_sobrepostos=categories,
                  alcance="Triagem por expressões. Artigo indicativo pode pertencer a citação. Conferir fonte, contexto, anexos, alterações e trechos tachados. Não determina vigência.")
    (OUT/"resumo.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report,ensure_ascii=False))

if __name__ == "__main__":
    main()
