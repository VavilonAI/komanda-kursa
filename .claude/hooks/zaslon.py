#!/usr/bin/env python3
import json
import os
import re
import shlex
import subprocess
import sys

KOREN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
HEREDOC = re.compile(r"<<-?\s*(['\"]?)([^\s'\"<>|&;()]+)\1([^\n]*)\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
KONEC = {";", "&&", "||", "&", "(", ")", "{", "}", "do", "then", "else"}
OBYORTKI = {"sudo", "command", "time", "nice", "timeout", "env", "exec", "xargs", "nohup", "if", "while", "until", "!"}
OBOLOCHKI = {"bash", "sh", "zsh", "dash"}
HEREDOC_V_OBOLOCHKU = re.compile(r"(?:^|[\s;&|(/])(?:bash|sh|zsh|dash)(?:\s+-\S+)*\s*$")
TA_ZHE_PAPKA = re.compile(r"\$\((?:pwd|git rev-parse --show-toplevel)\)")
SLOVA_BEZ_DELA = {"echo", "printf", "grep", "egrep", "rg", "git"}

FAIL_KLYUCHEY = re.compile(r"(?:^|/)\.env(?:\.(?!example|sample|template)\w+)?$|(?:^|/)\.dev\.vars(?:\.(?!example|sample)\w+)?$")
PECHAT = {"cat", "head", "tail", "less", "more", "bat", "nl", "strings", "xxd", "base64", "tac", "grep", "egrep", "rg", "sed", "awk",
          "cut", "sort", "uniq", "tr", "tee"}
TOLKO_IMENA = re.compile(r"\bcut\s+-d\s*=\s+-f\s*1(?![\d,-])|s/=\.\*|\b(?:grep|egrep|rg)\s+(?:-\w+\s+)*-[a-zA-Z]*[cqlL]"
                         r"|\bgrep\s+(?:-\w+\s+)*-[a-zA-Z]*o[a-zA-Z]*\s+[^\s.]+(?:\s|$)|\bawk\s+-F\s*=\s+(?!.*\$(?:0|2|NF))")
IMYA = r"(?:\w+_KEY|\w+_PASS|\w*TOKEN|\w*SECRET|\w*PASSWORD)(?:_\w+)?"
TAYNA = re.compile(rf"\$(?:{IMYA}(?!\w)|\{{{IMYA}(?!\w)(?!:?\+))")
IMYA_TAYNY = re.compile(IMYA)
V_FAIL = re.compile(r"^1?>{1,2}(?!&)")

OBLAKO = {("d1", "delete"), ("pages", "project", "delete"), ("kv", "namespace", "delete"), ("r2", "bucket", "delete"), ("vectorize", "delete"),
          ("delete",)}
STROKA_SQL = re.compile(r"'(?:[^']|'')*'")
KOMMENT_SQL = re.compile(r"/\*.*?\*/|--[^\n]*(?=\n)", re.S)
SKOBKI = re.compile(r"\([^()]*\)")
SQL_SNOS = re.compile(r"\bdrop\s+table\b|\btruncate\b|\balter\s+table\b.*\bdrop\b", re.I | re.S)
SQL_PRAVKA = re.compile(r"\bdelete\s+from\s+\S+|\bupdate\s+(?:or\s+\w+\s+)?(?!set\b)\S+\s+set\b", re.I)
SQL_GDE = re.compile(r"\bwhere\b(?!\s+(?:1\s*=\s*1|1|true)\s*$)", re.I)


def stroki_v_komandy(cmd):
    itog, kavychka, i = [], "", 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and kavychka != "'" and i + 1 < len(cmd):
            itog.append(" " if cmd[i + 1] == "\n" else cmd[i:i + 2])
            i += 2
            continue
        if c in "'\"" and kavychka in ("", c):
            kavychka = "" if kavychka else c
        if not kavychka and c == "#" and (not i or cmd[i - 1] in " \t\n;&|("):
            while i < len(cmd) and cmd[i] != "\n":
                i += 1
            continue
        if not kavychka and c == ">" and i and not re.match(r"[\d&>]", cmd[i - 1]):
            itog.append(" ")
        itog.append(" ; " if c == "\n" and not kavychka else c)
        i += 1
    return "".join(itog)


def slova(cmd):
    lex = shlex.shlex(stroki_v_komandy(cmd), posix=True, punctuation_chars=";&|()")
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def chasti(cmd):
    kusok, skobki, nomer = [], [], 0
    for s in slova(cmd):
        if s not in KONEC and not re.fullmatch(r"[;&()]+", s):
            kusok.append(s)
            continue
        zahvat = bool(kusok) and kusok[-1].endswith(("$", "<"))
        if kusok:
            yield kusok, tuple(skobki)
        kusok = []
        for znak in s:
            if znak == "(":
                nomer += 1
                skobki.append((nomer, zahvat))
            elif znak == ")" and skobki:
                skobki.pop()
    if kusok:
        yield kusok, tuple(skobki)


def bez_obyortki(kusok):
    i = 0
    while i < len(kusok) and (re.match(r"\w+=", kusok[i]) or kusok[i] in OBYORTKI
                              or (i and re.fullmatch(r"-\S+|\d+[smh]?", kusok[i]))):
        i += 1
    return [os.path.basename(kusok[i]), *kusok[i + 1:]] if i < len(kusok) else []


def podstavit(slovo, znayu):
    return re.sub(r"\$\{?(\w+)\}?", lambda m: znayu.get(m.group(1), m.group(0)), slovo)


def put(baza, kuda):
    kuda = os.path.expanduser(kuda)
    return kuda if "$" in kuda else os.path.normpath(os.path.join(baza, kuda))


def glavnaya(koren):
    """Папка курса, даже если заслон запущен из её рабочей копии: там .git — файл со ссылкой на главную."""
    try:
        with open(os.path.join(koren, ".git"), encoding="utf-8") as f:
            ssylka = re.match(r"gitdir: (.+)/\.git/worktrees/[^/\n]+\s*$", f.read())
        return os.path.realpath(os.path.join(koren, ssylka[1])) if ssylka else koren
    except OSError:
        return koren


def v_obshchey(papka):
    if "$" in papka:
        return False
    papka = os.path.realpath(papka)
    while papka != os.sep and not os.path.exists(os.path.join(papka, ".git")):
        papka = os.path.dirname(papka)
    return papka == glavnaya(KOREN)


def vetka(papka):
    try:
        r = subprocess.run(["git", "-C", papka, "symbolic-ref", "--short", "HEAD"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def push(args, papka):
    sila = any(a in ("--force", "--mirror") or a.startswith("--force-with-lease") or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a) for a in args)
    udalit = any(a == "--delete" or re.fullmatch(r"-[a-zA-Z]*d[a-zA-Z]*", a) for a in args)
    kuda = [a for a in args if not a.startswith("-")][1:]
    if not (sila or udalit or any(a[0] in "+:" for a in kuda)):
        return ""
    otkaz = "перезапись или удаление main. Нужен откат — `git revert` и обычный push."
    if "--mirror" in args or (sila and "--all" in args):
        return otkaz
    for a in kuda or ["HEAD"]:
        cel = a.lstrip("+").split(":")[-1]
        if cel in ("HEAD", "@"):
            cel = vetka(papka)
            if not cel:
                return "не видно, какую ветку перезапишет push. Назови её: `git push --force-with-lease origin <ветка>`."
        if re.search(r"(^|/)(main|master)$", cel) and (sila or udalit or a[0] in "+:"):
            return otkaz
    return ""


def git(kusok, papka, znayu):
    if kusok[0] != "git":
        return ""
    hvost = kusok[1:]
    while hvost and hvost[0].startswith("-"):
        if hvost[0] == "-C" and len(hvost) > 1:
            papka = put(papka, podstavit(hvost[1], znayu))
        hvost = hvost[2 if hvost[0] in ("-C", "-c") else 1:]
    if not hvost or "--help" in hvost or "-h" in hvost:
        return ""
    chto, args = hvost[0], hvost[1:]
    if chto == "push":
        return push(args, papka)
    if not v_obshchey(papka):
        return ""
    svoyo = "Своя работа — в рабочей копии: `git worktree add ../<папка>-<тема> -b <ветка>`."
    if "--autostash" in args:
        return f"--autostash в общей папке прячет чужие несохранённые файлы. {svoyo}"
    if (chto == "stash" and args[:1] not in (["list"], ["show"])) or chto in ("reset", "checkout", "switch") \
            or (chto == "clean" and not any(re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*|--dry-run", a) for a in args)) \
            or (chto == "restore" and "--staged" not in args) \
            or (chto == "rm" and "--cached" not in args and any(re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*|--force", a) for a in args)):
        return f"`git {chto}` в общей папке стирает чужие несохранённые файлы. {svoyo}"
    return ""


def kluchi(kusok, vnutri):
    if vnutri or any(V_FAIL.match(s) for s in kusok):
        return False
    zvenya, ryad = [], []
    for s in kusok + ["|"]:
        if s == "|":
            zvenya.append(bez_obyortki(ryad) or ryad[-1:])
            ryad = []
        else:
            ryad.append(s)
    zvenya = [z for z in zvenya if z]
    if not zvenya or TOLKO_IMENA.search(" ".join(kusok)):
        return False
    pervoe, poslednee = zvenya[0], zvenya[-1]
    if len(zvenya) > 1 and poslednee[0] not in PECHAT:
        return False
    if pervoe[0] in ("env", "printenv"):
        return len(pervoe) == 1 or (pervoe[0] == "printenv" and any(IMYA_TAYNY.search(a) for a in pervoe[1:]))
    if pervoe == ["export", "-p"]:
        return True
    if pervoe[0] in ("echo", "printf"):
        return any(TAYNA.search(a) for a in pervoe[1:])
    return any(z[0] in PECHAT and any(FAIL_KLYUCHEY.search(a) for a in z[1:]) for z in zvenya)


def oblako(kusok):
    while kusok and kusok[0] in ("npx", "bunx", "pnpm", "dlx", "exec"):
        kusok = [s for s in kusok[1:] if not s.startswith("-")]
    if not kusok or not re.fullmatch(r"wr|wrangler(?:@\S+)?", kusok[0]) or "--help" in kusok:
        return False
    delo = [s for s in kusok[1:] if not s.startswith("-")]
    return any(tuple(delo[:len(o)]) == o for o in OBLAKO)


def sql_vsyo(tekst):
    tekst = KOMMENT_SQL.sub(" ", STROKA_SQL.sub("''", tekst))
    for zapros in tekst.split(";"):
        if SQL_SNOS.search(zapros):
            return True
        if not SQL_PRAVKA.search(zapros):
            continue
        while SKOBKI.search(zapros):
            zapros = SKOBKI.sub(" ", zapros)
        if not SQL_GDE.search(zapros):
            return True
    return False


def prichina(cmd, papka, glubina=0):
    cmd = TA_ZHE_PAPKA.sub("$PWD", cmd)
    if glubina < 3:
        for h in HEREDOC.finditer(cmd):
            if HEREDOC_V_OBOLOCHKU.search(cmd[:h.start()].rsplit("\n", 1)[-1]):
                nashlos = prichina(h.group(0).split("\n", 1)[1].rsplit("\n", 1)[0], papka, glubina + 1)
                if nashlos:
                    return nashlos
    try:
        kuski = list(chasti(HEREDOC.sub(r"\3", cmd)))
    except ValueError:
        return ""
    znayu, papki, nazad = {"PWD": papka}, {(): papka}, papka
    for syroy, gde in kuski:
        if gde not in papki:
            papki[gde] = next(papki[gde[:i]] for i in range(len(gde) - 1, -1, -1) if gde[:i] in papki)
        papka = znayu["PWD"] = papki[gde]
        if all(re.match(r"\w+=", s) for s in syroy):
            znayu.update((k, podstavit(v, znayu)) for k, v in (s.split("=", 1) for s in syroy) if not v.endswith("$"))
            continue
        if kluchi(syroy, any(z for _, z in gde)):
            return "команда печатает ключи в окно. Значение нужно скрипту — прочитай его по имени внутри скрипта, без вывода; имена — `cut -d= -f1`."
        kusok = bez_obyortki(syroy)
        if not kusok:
            continue
        if kusok[0] in ("cd", "pushd", "popd"):
            papki[gde], nazad = nazad if kusok[0] == "popd" else put(papka, podstavit(kusok[1], znayu)) if len(kusok) > 1 else papka, papka
            continue
        vlozheno = " ".join(kusok[1:]) if kusok[0] == "eval" else ""
        if kusok[0] in OBOLOCHKI:
            vlozheno = next((b for a, b in zip(kusok, kusok[1:]) if re.fullmatch(r"-[a-z]*c", a)), "")
        if vlozheno and glubina < 3:
            nashlos = prichina(vlozheno, papka, glubina + 1)
        elif oblako(kusok):
            nashlos = "удаление базы, проекта или хранилища Cloudflare не вернуть. Это делает владелец сам."
        elif kusok[0] not in SLOVA_BEZ_DELA and "--remote" in kusok and any(sql_vsyo(s) for s in kusok):
            nashlos = "запрос к живой базе меняет или удаляет всю таблицу. Добавь WHERE и сними копию строк до записи."
        else:
            nashlos = git(kusok, papka, znayu)
        if nashlos:
            return nashlos
    return ""


def main():
    rol = nashlos = ""
    try:
        data = json.load(sys.stdin)
        rol, vhod = data.get("agent_type"), data.get("tool_input") or {}
        if any(FAIL_KLYUCHEY.search(vhod.get(pole) or "") for pole in ("file_path", "path", "glob")):
            nashlos = "файл ключей целиком не открывать. Значение читает скрипт по имени, без вывода; имена — `cut -d= -f1`."
        else:
            nashlos = prichina(vhod.get("command") or "", data.get("cwd") or os.getcwd())
    except Exception:
        nashlos = ""
    if nashlos:
        print(f"Остановлено заслоном курса: {nashlos}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
