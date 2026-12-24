"""Reconsulta diária da vigência informada pelo SIJUT para o lote de 296 atos."""
import datetime as dt
import hashlib
import json
import os
import urllib.request
import urllib.error
import http.client
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
BASE = "https://normasinternet2.receita.fazenda.gov.br/api/consulta-externa/ato"
AUDIT = ROOT / "auditoria"
COHORT = AUDIT / "conferencia-296-originais-2026-12-10.json"
OUTPUT = AUDIT / "vigencia-296-atual.jsonl"


def fetch(ident):
    ident = int(ident)
    url = f"{BASE}/{ident}/visao/original"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=45) as response:
                raw = response.read()
            doc = json.loads(raw)
            break
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                http.client.IncompleteRead, json.JSONDecodeError):
            if attempt == 2:
                raise
        print(f"Nova tentativa SIJUT para o ato {ident} após falha transitória", flush=True)
        time.sleep(3 * (2 ** attempt))
    if doc.get("idAto") != ident or doc.get("internet") is not True or doc.get("publicado") is not True:
        raise ValueError(f"Identidade ou publicação divergente para {ident}")
    return doc, url, hashlib.sha256(raw).hexdigest()


def main():
    day = dt.datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    members = json.loads(COHORT.read_text(encoding="utf8"))["sha256_oficial_por_id"]
    with ThreadPoolExecutor(3) as pool:
        originals = list(pool.map(fetch, sorted(map(int, members))))
        references = sorted({h["idAto"] for doc, _, _ in originals for h in doc["historico"]})
        related = dict(zip(references, pool.map(fetch, references)))
    deadlines = json.loads((AUDIT / "prazos-conferidos-296.json").read_text(encoding="utf8"))
    rows = []
    for doc, url, digest in originals:
        ident = doc["idAto"]
        start = doc.get("dataVigenciaInicio")
        flag = doc.get("vigente")
        status = "indeterminada"
        if start and dt.date.fromisoformat(start) > day:
            status = "inicio_posterior_ao_corte"
        elif start and isinstance(flag, bool):
            status = "vigente_segundo_o_SIJUT" if flag else "sem_vigencia_segundo_o_SIJUT"
        history = []
        for event in doc["historico"]:
            _, source, sha = related[event["idAto"]]
            history.append(dict(evento=event["texto"], inicio=event.get("dataInicioVigencia"), fonte=source, sha256=sha))
        row = dict(id=ident, data_corte=day.isoformat(), epigrafe=doc["epigrafeSimplificada"],
                   data_publicacao=doc.get("dataPublicacao"), inicio_informado=start,
                   marcador_vigente=flag, situacao_cadastral=status, visao_retornada=doc.get("visao"),
                   fonte=url, sha256_ficha=digest, historico=history)
        rule = deadlines.get(str(ident))
        if rule:
            if digest == rule["sha256_ficha"] and history and any(
                h["sha256"] == rule["sha256_prorrogacao"] for h in history
            ):
                end = rule["prazo_final"]
                row.update(prazo_adesao_ate=end, comparacao_prazo="transcorrido" if day.isoformat() > end
                           else "termo_final_no_corte" if day.isoformat() == end else "termo_final_posterior")
            else:
                row["comparacao_prazo"] = "revisar_fontes_alteradas"
        rows.append(json.dumps(row, ensure_ascii=False))
    if not rows:
        raise ValueError("Lote vazio")
    tmp = OUTPUT.with_suffix(".tmp")
    tmp.write_text("\n".join(rows) + "\n", encoding="utf8")
    os.replace(tmp, OUTPUT)


if __name__ == "__main__":
    main()
