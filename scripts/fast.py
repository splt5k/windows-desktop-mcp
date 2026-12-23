"""Caminho rápido: um comando simples em português vira uma ação, sem idas e voltas.

uso: python -I fast.py [--dry-run] "fecha o explorer da esquerda"
saída: uma linha. Código 0 = feito; 2 = não decidiu (deixar para a IA).
"""
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server as s

VERBS = {"close": r"fech(a|ar|e)", "minimize": r"minimiz(a|ar|e)",
         "maximize": r"maximiz(a|ar|e)", "focus": r"(foc(a|ar)|foque|traz(er)?)"}
APPS = {
    "explorer": (r"explorer|explorador", lambda w: w["exe"].lower() == "explorer.exe" and w["title"] != "Program Manager"),
    "terminal": (r"terminal|powershell", lambda w: w["exe"].lower() == "windowsterminal.exe"),
    "chrome": (r"chrome", lambda w: w["exe"].lower() == "chrome.exe"),
    "edge": (r"edge", lambda w: w["exe"].lower() == "msedge.exe"),
    "bloco de notas": (r"bloco de notas|notepad", lambda w: w["exe"].lower() == "notepad.exe"),
}
# Fechar o terminal encerra o que estiver rodando nele: fica fora do caminho rápido.
NO_CLOSE = {"terminal", "windowsterminal", "cmd", "powershell", "pwsh"}
FILLER = "o|a|os|as|de|do|da|na|no|para|pra|janela|que|esta|ta|minha|meu|ai|por favor"


def give_up(reason):
    print("IA:", reason)
    sys.exit(2)


def main(argv):
    dry = "--dry-run" in argv
    text = " ".join(a for a in argv if a != "--dry-run")
    t = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    has = lambda pattern: re.search(rf"\b({pattern})\b", t)

    verbs = [v for v, p in VERBS.items() if has(p)]
    apps = [a for a, (p, _) in APPS.items() if has(p)]
    if has("nao|nem|menos|exceto|todas|todos") or len(verbs) != 1 or len(apps) > 1:
        give_up("comando fora do padrão simples")
    verb = verbs[0]
    stem = lambda w: os.path.splitext(w["exe"].lower())[0]
    if apps:
        app, pattern, match = apps[0], APPS[apps[0]][0], APPS[apps[0]][1]
    else:
        # Programa fora da lista: o que sobrar da frase tem que ser o nome do executável.
        words = t
        for p in (VERBS[verb], "esquerda|direita", FILLER):
            words = re.sub(rf"\b({p})\b", " ", words)
        app = " ".join(re.findall(r"\w+", words))
        if not app or app == "explorer":
            give_up("comando fora do padrão simples")
        pattern, match = re.escape(app), lambda w: stem(w) == app
    # Sobrou palavra ("a aba", "e desenha uma casa") = o pedido é outro: não agir.
    rest = t
    for p in (VERBS[verb], pattern, "esquerda|direita", FILLER):
        rest = re.sub(rf"\b({p})\b", " ", rest)
    if re.search(r"\w", rest):
        give_up("comando tem mais do que o padrão simples")
    if verb == "close" and app in NO_CLOSE:
        give_up(f"fechar {app} precisa de confirmação")

    wins = [w for w in s._list_windows() if match(w)]
    left, right = has("esquerda"), has("direita")
    if left or right:
        v = s._virtual_rect()  # (x, y, largura, altura) de todos os monitores
        mid = v[0] + v[2] / 2
        center = lambda w: w["rect"][0] + w["rect"][2] / 2
        # janela minimizada não tem posição na tela
        wins = [w for w in wins if w["state"] != "minimized" and (center(w) < mid if left else center(w) > mid)]
    if len(wins) != 1:
        give_up(f"{len(wins)} janelas possíveis de {app}: " + " | ".join(w["title"] for w in wins))

    w = wins[0]
    if not dry:
        s._call_tool("window_control", {"action": verb, "hwnd": w["hwnd"]})  # passa pela trava
    print("simulado" if dry else "enviado", verb, w["title"])


if __name__ == "__main__":
    main(sys.argv[1:])
