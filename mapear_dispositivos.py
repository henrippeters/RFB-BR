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


CLAUSE = re.compile(
    r"Art\.\s*(\d+)(?:º|°|o|\.)?\s*[-–]?\s*"
    r"(?:Est[ae]|O presente|A presente) (?:Portaria|Instrução Normativa|Resolução|"
    r"Ato Declaratório Executivo|Ato Declaratório|Ato Declaratório Interpretativo|"
    r"Decreto|Lei|Ato|Ordem de Serviço) entra em vigor na data de (?:sua|sua própria) "
    r"publicação(?: no Diário Oficial da União)?\.", re.I)

def validar_clausula(doc, row, hits):
    import datetime as dt
    candidates = [h for h in hits if "vigencia" in h["sinais"]]
    if len(candidates) != 1:
        return
    hit = candidates[0]
    segment = doc["outrosSegmentos"][hit["posicao"]-1]
    body = " ".join(html.unescape(TAG.sub(" ", segment["textoIntegra"])).split())
    match = CLAUSE.fullmatch(body)
    if not match:
        return
    reasons = []
    if any(segment.get(k) for k in ("agendado","tachado","omitir","ancorasDestino","ancorasOrigem")) or not hit["id_segmento"]:
        reasons.append("segmento_vinculado_ou_inseguro")
    if doc.get("ehRepublicado") or doc.get("dataRepublicador") or doc.get("historico") or doc.get("integro") is not True:
        reasons.append("revisar_historico_ou_integridade")
    if any(set(h["sinais"]) & {"efeitos","transicao","prazo"} for h in hits):
        reasons.append("outra_clausula_temporal")
    pub = doc.get("dataPublicacao")
    try:
        date = dt.date.fromisoformat(pub)
        display = date.strftime("%d/%m/%Y")
        if row.get("dataPublicacao") != display or doc.get("dataVigenciaInicio") != pub:
            reasons.append("datas_divergentes")
        if re.search(r"página 0\b",doc.get("dadosPublicacao") or "") or not re.match(r"^Publicado\(a\) no DOU de "+re.escape(display)+r"(?=,|$)",doc.get("dadosPublicacao") or ""):
            reasons.append("referencia_dou_inconclusiva")
    except (ValueError, TypeError):
        reasons.append("data_invalida")
    return dict(artigo=match[1], id_segmento=hit["id_segmento"], posicao=hit["posicao"],
                sha256_texto_integra=hit["sha256_texto_integra"], referencia=doc.get("dadosPublicacao"),
                inicio_cadastral=doc.get("dataVigenciaInicio"), motivos=reasons,
                resultado="revisar" if reasons else "clausula_e_cadastro_coincidentes")

def carregar_revisoes():
    base = Path("auditoria/efeitos")
    fontes = [
        ("refis-efeitos-individuais.json", "linhas"),
        ("refis-insubsistencias.json", "linhas"),
        ("2026-12-22-dou-175.json", "referencias"),
    ]
    itens = {}
    for nome, chave in fontes:
        for item in json.loads((base/nome).read_bytes())[chave]:
            if chave == "referencias" and "cadastro_documental" not in item:
                continue
            ident = str(item["id"])
            if ident in itens or not re.fullmatch("[a-f0-9]{64}", item["sha256_sijut"]):
                raise ValueError("Referência de revisão inválida: " + ident)
            itens[ident] = (item["sha256_sijut"], nome)
    return itens


def classificar_revisao(ident, sha, original, pares):
    if sha == original:
        return "mesmo_hash"
    par = pares.get(ident)
    if (par and sha and par.get("original") == original and par.get("vigente") == sha
            and par.get("diferencas") and all(
                campo in ("/visao", "/epigrafe/orgaos/0/prioridadeOrgao")
                for campo, antes, depois in par["diferencas"])):
        return "par_com_texto_identico"
    return "conferir_outra_versao"


def main():
    pares = json.loads(Path("auditoria/efeitos/pares-sijut-151.json").read_bytes())["pares"]
    revisoes = carregar_revisoes()
    cruzamento, motivos, grupos = Counter(), Counter(), Counter()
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
            revisao = revisoes.get(ident)
            vinculada = False
            if revisao:
                classe = classificar_revisao(ident, sha, revisao[0], pares)
                cruzamento[classe] += 1
                vinculada = classe != "conferir_outra_versao"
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
            if vinculada:
                record["referencia_revisao_parcial"] = "auditoria/efeitos/" + revisao[1]
            check = validar_clausula(doc, row, hits)
            if check:
                record["conferencia_publicacao"] = check
                totals[check["resultado"]] += 1
                if check["resultado"] == "revisar":
                    motivos.update(check["motivos"])
                    grupos[" + ".join(sorted(set(check["motivos"])))] += 1
                    if vinculada:
                        cruzamento["revisar_com_evidencia_parcial"] += 1
            lines.append(json.dumps(record, ensure_ascii=False, separators=(",",":"))+"\n")
        (OUT/(part.stem+".jsonl.gz")).write_bytes(gzip.compress("".join(lines).encode(),compresslevel=5,mtime=0))
        print(part.stem, len(lines), flush=True)
    if index["diferenca"] or len(seen)!=index["registros_unicos"] or len(seen)!=index["total_consulta"] or not seen:
        raise ValueError("Corte incompleto")
    cruzamento["fora_do_indice"] = len(set(revisoes) - seen)
    if sum(grupos.values()) != totals["revisar"]:
        raise ValueError("Contagem de revisões inconsistente")
    report = dict(motivos_sobrepostos=motivos, grupos_exclusivos=grupos,
                  refis_revisoes_parciais=cruzamento,
                  corte_indice=index["consulta"], indexados=len(seen), totais=totals,
                  sinais_sobrepostos=categories,
                  alcance="Conferência de cláusulas expressas de entrada na publicação com a ficha, o índice e a referência bibliográfica do SIJUT. Não confere o fac-símile nem determina aplicabilidade. Triagem por expressões. Artigo indicativo pode pertencer a citação. Conferir fonte, contexto, anexos, alterações e trechos tachados. Não determina vigência.")
    (OUT/"resumo.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report,ensure_ascii=False))

if __name__ == "__main__":
    main()
