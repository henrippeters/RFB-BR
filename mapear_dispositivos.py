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



MESES = "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split()
DATA = r"(\d{1,2})(?:º|°|o)? de (" + "|".join(MESES) + r") de (\d{4})"
EFEITO = re.compile(r"(?:(?:produz(?:indo|irá|em|irão)?|surt(?:indo|irá|em|irão)?) (?:os )?(?:seus )?efeitos(?: financeiros| tributários)? (?:a partir de|desde|a contar de|em)|com efeitos (?:a partir de|desde|a contar de)|efeitos retroativos a) (?:o dia |dia )?" + DATA + r"(?=$|[.,;:\s])",re.I)


def classificar_efeito(body, pub):
    """Leitura documental, sem projetar datas para outros dispositivos."""
    import datetime as dt
    s = body.lower()
    achados = {}
    flags = []
    for tag, regra in (
        ("negacao",r"\bnão (?:produz\w*|surt\w*|terá|terão) (?:quaisquer )?efeitos?"),
        ("recurso",r"efeito (?:suspensivo|devolutivo)|sem efeito suspensivo"),
        ("desfazimento",r"(?:torn\w+|fic\w+|declar\w+|deix\w+) sem efeito"),
        ("condicao",r"\b(?:se |caso |depende|condicion\w+|desde que|na hipótese|sob pena|após |mediante )"),
        ("relativo",r"(?:mês|dia|ano|semestre|trimestre|período)\s+(?:imediatamente )?(?:subsequente|seguinte)|a contar da|a partir da|a partir do|contados? d[ao]"),
        ("publicacao",r"(?:data d[ae] (?:sua )?publicação|publicação (?:deste|desta))"),
        ("retroatividade",r"\bretro(?:ag\w+|ativ\w+)"),
        ("escopo",r"\bpara (?:os |todos os |fins e )?efeitos?\b"),
        ("ressalva",r"\b(?:salvo|exceto|ressalvad\w+|observad\w+|sem prejuízo)\b"),
    ):
        if re.search(regra,s):
            flags.append(tag)
    datas = list(re.finditer(r"\b(\d{1,2})([./-])(\d{1,2})\2(\d{4})\b",s))
    elo = re.search(r"\b(?:efeitos?(?: tributários| financeiros)? (?:a partir de|desde|em|a contar de)|efeitos? retroativos? a|eficácia a partir de) (?:o dia |dia )?(\d{1,2})([./-])(\d{1,2})\2(\d{4})\b",s)
    if elo:
        try:
            data = dt.date(int(elo[4]),int(elo[3]),int(elo[1]))
            inicio = dt.date.fromisoformat(pub)
        except (ValueError,TypeError):
            return dict(tipo="data_invalida",alertas=flags)
        achados.update(data_mencionada=data.isoformat(), expressao=elo[0],
                        relacao_publicacao="anterior" if data<inicio else "posterior" if data>inicio else "mesma_data")
        if len(datas)>1 or re.search(DATA,s,re.I):
            flags.append("outras_datas")
    if elo:
        tipo="data_numerica_revisar" if flags else "data_numerica_expressa"
    elif "recurso" in flags:
        tipo="efeito_processual"
    elif "negacao" in flags:
        tipo="negacao_de_efeitos"
    elif "desfazimento" in flags:
        tipo="ato_sem_efeito"
    elif "retroatividade" in flags:
        tipo="retroatividade"
    elif "relativo" in flags:
        tipo="marco_relativo"
    elif "condicao" in flags:
        tipo="condicao"
    elif "publicacao" in flags:
        tipo="mencao_publicacao"
    elif "escopo" in flags and not re.search(r"produz|surtirá|eficácia|a partir|desde |vigor|até |retroag",s):
        tipo="expressao_de_escopo"
    else:
        tipo="contexto_pendente"
    return dict(tipo=tipo,alertas=flags,**achados)


def detalhar(doc, hits, check, stats):
    import datetime as dt
    partes = []
    for h in hits:
        if not set(h["sinais"]) & {"efeitos","transicao","prazo"}:
            continue
        s = doc["outrosSegmentos"][h["posicao"]-1]
        raw = s.get("textoIntegra") or ""
        body = " ".join(html.unescape(TAG.sub(" ",raw)).split())
        rec = {k:h[k] for k in ("posicao","id_segmento","sha256_texto_integra","artigo_indicativo")}
        matches = list(EFEITO.finditer(body))
        if (not h["id_segmento"] or any(s.get(k) for k in ("omitir","agendado","tachado","ancorasDestino","ancorasOrigem"))
            or re.search(r"<(?:del|s|strike)\b|line-through",raw,re.I)):
            classe = "segmento_inseguro"
        elif len(matches)>1:
            classe = "multiplas_datas_de_efeito"
        elif matches:
            m = matches[0]
            rec["trecho"] = m[0]
            try:
                data = dt.date(int(m[3]), MESES.index(m[2].lower())+1, int(m[1]))
                pub = dt.date.fromisoformat(doc["dataPublicacao"])
            except (ValueError,TypeError,KeyError):
                classe = "data_invalida"
            else:
                rec["data_mencionada"] = data.isoformat()
                rec["relacao_publicacao"] = "anterior" if data<pub else "posterior" if data>pub else "mesma_data"
                risco = (not ARTICLE.match(body) or re.search(r'["“”]|não |salvo|exceto|condicion|ressalv|desde que|\bse |caso |revog|alterad|redação|observad|conforme',body,re.I)
                         or body[m.end():] not in ("",".") or len(re.findall(DATA,body,re.I))!=1
                         or check["motivos"]!=["outra_clausula_temporal"])
                classe = "data_expressa_revisar_contexto" if risco else "data_expressa_em_artigo"
        elif "efeitos" in h["sinais"]:
            classe = "efeito_sem_padrao_de_data_unica"
            rec["leitura"] = classificar_efeito(body,doc.get("dataPublicacao"))
        elif "transicao" in h["sinais"]:
            classe = "transicao_ou_ressalva"
        else:
            classe = "prazo_ou_marco"
        rec["classe"] = classe
        partes.append(rec)
    if partes:
        stats["atos_com_segmentos_adicionais"] += 1
        stats.update({ "segmentos_"+k:v for k,v in Counter(p["classe"] for p in partes).items() })
        if any(p["classe"]=="data_expressa_em_artigo" for p in partes):
            stats["atos_com_data_expressa_em_artigo"] += 1
    else:
        stats["atos_sem_segmento_adicional_sinalizado"] += 1
    return partes

def main():
    detalhe = Counter()
    arquivo_datas = "auditoria/efeitos/revisao-648.json"
    base_datas = json.loads(Path(arquivo_datas).read_bytes())
    datas = {(r["id"], r["posicao"]): r for r in base_datas["segmentos"]}
    if len(datas) != base_datas["datas"]:
        raise ValueError("Segmentos ausentes ou duplicados na revisão")
    ligados = set()
    diferencas = []
    prova_datas = "auditoria/efeitos/2026-12-31/pares-33.json"
    pares_datas = json.loads(Path(prova_datas).read_bytes())["pares"]
    controle = Counter()
    leituras, marcas = Counter(), Counter()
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
                    record["analise_adicional"] = detalhar(doc,hits,check,detalhe)
                    for seg in record["analise_adicional"]:
                        if "leitura" in seg:
                            leituras[seg["leitura"]["tipo"]] += 1
                            marcas.update(seg["leitura"]["alertas"])
                        if seg["classe"] != "data_expressa_revisar_contexto":
                            continue
                        chave = (int(ident),seg["posicao"])
                        r = datas.get(chave)
                        if not r:
                            controle["novos"] += 1
                            continue
                        atuais = dict(sha256=sha, sha256_segmento=seg["sha256_texto_integra"],
                            segmento=seg["id_segmento"], efeito=seg["data_mencionada"],
                            segmento_vigencia=check["id_segmento"], publicacao=doc["dataPublicacao"],
                            inicio_cadastral=check["inicio_cadastral"],
                            ressalvas=sorted(set(check["motivos"]) - {"outra_clausula_temporal"}))
                        campos = {k:[r[k],v] for k,v in atuais.items()
                                  if (sorted(r[k]) if k=="ressalvas" else r[k]) != v}
                        if (set(campos) == {"sha256"} and pares_datas.get(ident) == campos["sha256"]):
                            seg["equivalencia_documental"] = prova_datas
                            controle["alteracao_exclusiva_prioridade_orgao"] += 1
                        elif campos:
                            diferencas.append(dict(id=int(ident),posicao=seg["posicao"],
                                fonte=row.get("urlVisualizacao"),campos=campos,
                                segmento_inalterado=r["sha256_segmento"]==atuais["sha256_segmento"]))
                            controle["divergentes"] += 1
                            continue
                        ligados.add(chave)
                        seg["revisao_documental"] = arquivo_datas
                        seg["objeto"] = r["objeto"]
                        seg["ressalvas"] = r["ressalvas"]
                        for campo in ("fim_expresso","condicao","dispositivo","janela_opcao","continuacao_do_segmento_anterior"):
                            if campo in r:
                                seg[campo] = r[campo]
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
    if detalhe["atos_com_segmentos_adicionais"] + detalhe["atos_sem_segmento_adicional_sinalizado"] != totals["revisar"]:
        raise ValueError("Fila incompleta")
    controle.update(vinculados=len(ligados), sem_vinculo_na_base=len(datas)-len(ligados))
    if sum(leituras.values()) != detalhe["segmentos_efeito_sem_padrao_de_data_unica"]:
        raise ValueError("Faltam segmentos na classificação")
    (OUT/"confronto-datas.json").write_text(json.dumps(dict(
        criterio="Pares anterior e atual. Mesmo segmento não basta para validar efeito do ato.",
        campos=Counter(k for item in diferencas for k in item["campos"]),
        divergencias=diferencas,
        sem_correspondencia=sorted(set(datas)-ligados-{(x["id"],x["posicao"]) for x in diferencas})),
        ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    report = dict(efeitos_por_tipo=leituras,alertas_sobrepostos=marcas,revisao_datas=controle, analise_adicional=detalhe, motivos_sobrepostos=motivos, grupos_exclusivos=grupos,
                  refis_revisoes_parciais=cruzamento,
                  corte_indice=index["consulta"], indexados=len(seen), totais=totals,
                  sinais_sobrepostos=categories,
                  alcance="Conferência de cláusulas expressas de entrada na publicação com a ficha, o índice e a referência bibliográfica do SIJUT. Não confere o fac-símile nem determina aplicabilidade. Datas mencionadas são comparadas à publicação, sem inferir destinatário, ocorrência de condições ou início dos efeitos do ato inteiro. Triagem por expressões. Artigo indicativo pode pertencer a citação. Conferir fonte, contexto, anexos, alterações e trechos tachados. Não determina vigência.")
    (OUT/"resumo.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report,ensure_ascii=False))

if __name__ == "__main__":
    main()
