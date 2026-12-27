"""Gera painel.html a partir de modelo.html e dados.json."""
import json
from pathlib import Path

aqui = Path(__file__).resolve().parent
dados = json.loads((aqui / "dados.json").read_text(encoding="utf-8"))
html = (aqui / "modelo.html").read_text(encoding="utf-8")
html = html.replace("/*DADOS*/null", json.dumps(dados, ensure_ascii=False).replace("</", "<\\/"))
(aqui / "painel.html").write_text(html, encoding="utf-8")
