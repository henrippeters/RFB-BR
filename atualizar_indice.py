"""Reconstroi o indice publico do Sistema Normas, preservando a autoria de cada ato."""
import datetime
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API = "https://normas.receita.fazenda.gov.br/api/indexacao/ato/pesquisar"
TODAY = datetime.date.today()

def search(page=1, start=None, end=None, size=1000):
    filters = dict(tipoPesquisa="formulario", tipoData="dataPublicacao",
                   apenasAtosVigentes=False, apenasAtosInternos=False, publicado=True,
                   internet=True, ordenacaoColuna="publicacao", ordenacaoDirecao="desc",
                   termo="", dataInicio="", dataFim="", anoAto="", numeroAto="",
                   orgaosSelecionados="", tiposAtosSelecionados="", refino={},
                   skipAggregations=False,
                   paginacaoPaginaAtual=page, paginacaoQuantidadePorPagina=size)
    if start:
        filters.update(dataInicio=start, dataFim=end)
    request = urllib.request.Request(API, data=json.dumps(filters).encode(),
                                     headers={"Content-Type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 400:
                detail = exc.read(512).decode("utf8", errors="replace")
                raise ValueError(f"SIJUT HTTP 400, página {page}, {start} a {end}: {detail}") from exc
            if exc.code not in {408, 429, 500, 502, 503, 504} or attempt == 3:
                raise
            time.sleep(2 ** attempt)
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)

def collect(period):
    first, last = period
    start, end = "01/01/" + str(first), "31/12/" + str(last)
    response = search(start=start, end=end)
    expected = response["quantidadeTotal"]
    records = {}
    for page in range(1, response["quantidadePaginas"] + 1):
        if page > 1:
            response = search(page, start, end)
        for act in response["atos"]:
            record = {k: act.get(k) for k in ("idAto", "numeroAto", "anoAto", "dataAto",
                      "dataPublicacao", "tipoAto", "orgaos", "ementa", "vigente",
                      "resumoRevogado", "revigorado", "resumoRevigorado", "urlVisualizacao")}
            records[act["idAto"]] = record
    if len(records) != expected:
        raise ValueError(f"{first}-{last}: {len(records)} de {expected}")
    folder = ROOT / "indice"
    folder.mkdir(exist_ok=True)
    dest = folder / f"{first}-{last}.jsonl"
    tmp = dest.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as out:
        for key in sorted(records):
            out.write(json.dumps(records[key], ensure_ascii=False) + "\n")
    tmp.replace(dest)
    return set(records)

def main():
    total = search(size=1)["quantidadeTotal"]
    periods = [(1800, 1979)] + [(year, year) for year in range(1980, TODAY.year + 1)]
    seen = set()
    with ThreadPoolExecutor(3) as pool:
        for ids in pool.map(collect, periods):
            seen.update(ids)
    report = dict(consulta=TODAY.isoformat(), registros_unicos=len(seen), total_consulta=total,
                  diferenca=total-len(seen), api=API, criterio="Atos publicos do sistema por data de publicacao")
    (ROOT / "cobertura.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(report)
    if len(seen) != total:
        raise SystemExit("Divergencia de cobertura. Verificar atos sem data e alteracoes no indice.")

if __name__ == "__main__":
    main()
