#!/usr/bin/env python3
"""Штат курса: сверка состава, смена модели, проверка маршрутов.

  sostav.py proverit              карточки, таблицы, методики и модель сходятся, KURS.md заполнен
  sostav.py model claude-opus-X-Y сменить модель во всех карточках
  sostav.py marshruty [МОДЕЛЬ]    тимлид раскладывает просьбы по ролям: .claude/marshruty.json и свои — marshruty-kursa.json"""
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

KURS = pathlib.Path(__file__).resolve().parent.parent
KARTOCHKI = KURS / ".claude" / "agents"
MODEL_KARTOCHKI = r"^model: (\S+)$"
NOMER_MODELI = r"claude-[a-z]+-\d+(?:-\d{1,2})?"
INSTRUMENTY = {"Read", "Write", "Edit", "Bash", "Grep", "Glob", "Skill", "ToolSearch", "WebFetch", "WebSearch", "Agent", "Monitor", "TaskStop",
               "SendMessage", "AskUserQuestion"}
NE_IZ_KURSA = {"Explore"}
STROK_PAMYATI, OPISANIE, NA_PROBE, PRINYATO, DNEY_NA_PROBU = 250, 480, 2, 8, 35


def chitat(put):
    return (KURS / put).read_text(encoding="utf-8")


def shapka(tekst):
    m = re.match(r"---\n(.*?)\n---\n", tekst, re.S)
    polya, posledniy = {}, None
    for stroka in (m.group(1) if m else "").split("\n"):
        klyuch = re.match(r"(\w+):\s*(.*)", stroka)
        if klyuch:
            posledniy = klyuch.group(1)
            polya[posledniy] = "" if klyuch.group(2) in (">-", ">", "|") else klyuch.group(2)
        elif posledniy:
            polya[posledniy] = f"{polya[posledniy]} {stroka.strip()}".strip()
    return polya


def instrumenty(polya):
    stroka = polya.get("tools", "")
    zovyot = re.search(r"\bAgent\(([^)]*)\)", stroka)
    return ({t.strip() for t in re.sub(r"\([^)]*\)", "", stroka).split(",") if t.strip()},
            {a.strip() for a in zovyot.group(1).split(",")} if zovyot else set())


def skilly_mashiny():
    kesh = pathlib.Path.home() / ".claude" / "plugins" / "cache"
    return ({f"{p.parts[-5]}:{p.parts[-2]}" for p in kesh.glob("*/*/*/skills/*/SKILL.md")}
            | {f"{p.parts[-4]}:{p.stem}" for p in kesh.glob("*/*/*/agents/*.md")}) if kesh.is_dir() else set()


def proverit_kartochki(karty):
    ploho, komanda, timlid = [], chitat("CLAUDE.md"), karty["kurs"]
    polya_timlida = shapka(timlid)
    stavka, skilly = (polya_timlida.get("model"), polya_timlida.get("effort")), skilly_mashiny()
    if stavka[0] and not re.fullmatch(NOMER_MODELI, stavka[0]):
        ploho.append(f"kurs: модель «{stavka[0]}» — нужен полный номер или никакой")
    for imya, tekst in karty.items():
        polya = shapka(tekst)
        if polya.get("name") != imya:
            ploho.append(f"{imya}: в карточке имя «{polya.get('name')}»")
        if (polya.get("model"), polya.get("effort")) != stavka:
            ploho.append(f"{imya}: модель {polya.get('model')} {polya.get('effort')}, у тимлида {stavka[0]} {stavka[1]}")
        if not 60 <= len(polya.get("description", "")) <= OPISANIE:
            ploho.append(f"{imya}: описание {len(polya.get('description', ''))} знаков, нужно 60–{OPISANIE}")
        dano, zovyot = instrumenty(polya)
        if not dano:
            ploho.append(f"{imya}: нет списка tools — агент получит все коннекторы")
        ploho += [f"{imya}: незнакомый инструмент {t}" for t in sorted(dano - INSTRUMENTY) if not t.startswith("mcp__")]
        if imya == "kurs" and zovyot - NE_IZ_KURSA != set(karty) - {"kurs"}:
            ploho.append(f"kurs: Agent(…) расходится с карточками: {', '.join(sorted((zovyot - NE_IZ_KURSA) ^ (set(karty) - {'kurs'})))}")
        ploho += [f"{imya}: нет в {gde}" for tablica, gde in ((komanda, "CLAUDE.md"), (timlid.split("\n---\n", 1)[-1], "таблице тимлида"))
                  if f"`{imya}`" not in tablica and imya != "kurs"]
        if skilly:
            ploho += [f"{imya}: нет скилла {s}" for s in re.findall(r"`([a-z][\w-]+:[\w-]+)`", tekst) if s not in skilly]
    for gde, tekst in {"CLAUDE.md": komanda, **karty}.items():
        ploho += [f"{gde}: названа роль {r}, карточки нет" for r in sorted(set(re.findall(r"\bkurs-[a-z0-9]+\b", tekst)) - set(karty))]
    return ploho, stavka[0], bool(skilly) or not re.search(r"`[a-z][\w-]+:[\w-]+`", "".join(karty.values()))


def razdel(tekst, nazvanie):
    nashli = re.search(rf"^## {nazvanie}\n(.*?)(?=^## |\Z)", tekst, re.M | re.S)
    return [b for b in re.split(r"^### ", nashli[1], flags=re.M)[1:]] if nashli else []


def proverit_metodiki(karty):
    ploho, zametki, segodnya = [], [], dt.date.today()
    for p in sorted((KURS / "методики").glob("*.md")):
        if p.stem == "README":
            continue
        if p.stem not in karty:
            ploho.append(f"методики/{p.name}: такой роли нет")
        tekst = p.read_text(encoding="utf-8")
        for nazvanie, predel in (("На пробе", NA_PROBE), ("Принято", PRINYATO)):
            if len(razdel(tekst, nazvanie)) > predel:
                ploho.append(f"методики/{p.name}: «{nazvanie}» — {len(razdel(tekst, nazvanie))}, можно до {predel}")
        for proba in razdel(tekst, "На пробе"):
            kto = f"методики/{p.name}: «{proba.split(chr(10))[0].strip()}»"
            srok = re.search(r"^Успех: .*Решить до (\d\d)\.(\d\d)\.(\d{4})", proba, re.M)
            try:
                do = dt.date(int(srok[3]), int(srok[2]), int(srok[1]))
            except (TypeError, ValueError):
                ploho.append(f"{kto} — нет строки «Успех: … Решить до ДД.ММ.ГГГГ»")
                continue
            ishodov = len(re.findall(r"^- \S", proba.split("Исходы:", 1)[-1], re.M)) if "Исходы:" in proba else 0
            if (do - segodnya).days > DNEY_NA_PROBU:
                ploho.append(f"{kto} — проба дольше {DNEY_NA_PROBU} дней")
            elif do <= segodnya or ishodov >= 3:
                zametki.append(f"{kto} — пора решать")
    return ploho, zametki


def proverit_kurs():
    if not (KURS / "KURS.md").is_file():
        return ["KURS.md: файла нет, команда не знает, какой курс ведёт"], []
    ploho = [] if re.search(r"^@KURS\.md$", chitat("CLAUDE.md"), re.M) else ["CLAUDE.md: нет строки @KURS.md, роли не увидят курс"]
    pusto = []
    for stroka in chitat("KURS.md").splitlines():
        if re.search(r"<[^<>]+>", stroka) and not stroka.startswith("<!--"):
            yacheyki = [x.strip() for x in stroka.strip("|").split("|")]
            pusto.append(yacheyki[0] if len(yacheyki) > 1 else stroka.lstrip("#- ")[:40])
    return ploho, [f"KURS.md: не решено — {'; '.join(pusto)}"] if pusto else []


def proverit_nabor():
    opis = KURS / ".claude" / "nabor.json"
    if not opis.is_file():
        return []
    fayly = json.loads(opis.read_text(encoding="utf-8"))["fayly"]
    svoi = [put for put, hesh in fayly.items() if not (KURS / put).is_file() or hashlib.sha256((KURS / put).read_bytes()).hexdigest() != hesh]
    return [f"поправлено здесь, а не в наборе, обновление их не тронет: {', '.join(svoi)}"] if svoi else []


def proverit():
    karty = {p.stem: p.read_text(encoding="utf-8") for p in sorted(KARTOCHKI.glob("*.md"))}
    ploho, model, skilly_vidny = proverit_kartochki(karty)
    zametki = proverit_nabor()
    for p, z in (proverit_metodiki(karty), proverit_kurs()):
        ploho, zametki = ploho + p, zametki + z
    for p in sorted((KURS / "память").glob("*.md")):
        strok = len(p.read_text(encoding="utf-8").splitlines())
        if p.stem not in {*karty, "README"}:
            ploho.append(f"память/{p.name}: такой роли нет, её никто не прочтёт")
        elif strok > STROK_PAMYATI:
            zametki.append(f"память/{p.name}: {strok} строк, предел {STROK_PAMYATI}")
    for x in ploho:
        print("КРАСНО:", x)
    for x in zametki:
        print("заметка:", x)
    print(f"{'КРАСНО' if ploho else 'ЗЕЛЕНО'}: ролей {len(karty)}, модель {model or 'сессии'}, ошибок {len(ploho)}, заметок {len(zametki)}"
          + ("" if skilly_vidny else "; скиллы НЕ ПРОВЕРЕНЫ: плагинов здесь нет"))
    return bool(ploho)


def model(novaya):
    if not re.fullmatch(NOMER_MODELI, novaya):
        sys.exit("нужен полный номер, например claude-opus-5-6: короткое имя означает версию родительской сессии")
    teksty = {p: p.read_text(encoding="utf-8") for p in sorted(KARTOCHKI.glob("*.md"))}
    bez_modeli = [p.name for p, tekst in teksty.items() if not re.search(MODEL_KARTOCHKI, tekst, re.M)]
    if bez_modeli:
        sys.exit(f"ничего не менял, строки с моделью нет: {', '.join(bez_modeli)}")
    for p, tekst in teksty.items():
        p.write_text(re.sub(MODEL_KARTOCHKI, f"model: {novaya}", tekst, count=1, flags=re.M), encoding="utf-8")
    print(f"модель {novaya} — в {len(teksty)} карточках. Дальше: sostav.py proverit и marshruty.")


def marshruty(nomer_modeli=None):
    nabor = []
    for imya in ("marshruty.json", "marshruty-kursa.json"):
        if (KURS / ".claude" / imya).is_file():
            nabor += json.loads((KURS / ".claude" / imya).read_text(encoding="utf-8"))
    roli = sorted(p.stem for p in KARTOCHKI.glob("*.md"))
    lishnie = {rol for _, rol in nabor} - set(roli)
    if lishnie:
        sys.exit(f"в списке просьб роли, которых нет: {', '.join(sorted(lishnie))}")
    shema = {"type": "object", "required": ["otvety"], "properties": {"otvety": {"type": "array", "items": {
        "type": "object", "required": ["n", "rol"], "properties": {"n": {"type": "integer"}, "rol": {"type": "string", "enum": roli}}}}}}
    vopros = ("Проверка маршрутов. Ничего не запускай и файлы не открывай: назови роль, которой отдал бы каждую просьбу владельца первой; kurs — делаешь сам.\n"
              + "\n".join(f"{n}. {prosba}" for n, (prosba, _) in enumerate(nabor)))
    cmd = ["claude", "-p", "--agent", "kurs", "--output-format", "json", "--no-session-persistence", "--json-schema", json.dumps(shema)]
    if nomer_modeli:
        cmd += ["--model", nomer_modeli]
    sreda = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDECODE", "CLAUDE_CODE_SESSION", "CLAUDE_CODE_CHILD", "CLAUDE_CODE_MESSAGING"))}
    try:
        r = subprocess.run(cmd, input=vopros, capture_output=True, text=True, cwd=KURS, env=sreda, timeout=600)
        otvet = json.loads(r.stdout)
        dali = {o["n"]: o["rol"] for o in otvet["structured_output"]["otvety"]}
    except (OSError, subprocess.TimeoutExpired) as e:
        sys.exit(f"НЕ ПРОВЕРЕНО: claude не ответил, {type(e).__name__}")
    except (ValueError, KeyError, TypeError):
        sys.exit(f"НЕ ПРОВЕРЕНО: ответа нет, код {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}")
    mimo = [(p, zhdali, dali.get(n)) for n, (p, zhdali) in enumerate(nabor) if dali.get(n) != zhdali]
    for prosba, zhdali, dal in mimo:
        print(f"мимо: «{prosba}» — ждали {zhdali}, отдал {dal}")
    print(f"{len(nabor) - len(mimo)} из {len(nabor)}, модель {', '.join(otvet.get('modelUsage') or {})}")
    return bool(mimo)


if __name__ == "__main__":
    komandy = {"proverit": (proverit, (0,)), "model": (model, (1,)), "marshruty": (marshruty, (0, 1))}
    delo, skolko = komandy.get(sys.argv[1] if len(sys.argv) > 1 else "", (None, ()))
    if len(sys.argv) - 2 not in skolko:
        sys.exit(__doc__)
    sys.exit(delo(*sys.argv[2:]) or 0)
