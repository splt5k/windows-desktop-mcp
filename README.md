# windows-desktop-mcp

Servidor MCP local que dá a um assistente de IA olhos e mãos no Windows: ele vê a tela, organiza janelas, clica, digita e abre programas. A IA decide, o servidor executa.

Feito em Python puro (nenhum pacote `pip`), com Win32 via `ctypes`, e um pequeno auxiliar em C# para localizar botões e campos.

> **Atenção:** quem usa este servidor controla a sua tela, mouse, teclado e área de transferência. O servidor não pede confirmação sozinho. Use apenas com clientes em que você confia e acompanhe o que é executado.

## Ferramentas

| Ferramenta | Para que serve |
|---|---|
| `screenshot` | Captura a tela, um monitor, uma janela ou um recorte |
| `windows` | Lista janelas abertas |
| `window_control` | Foca, minimiza, maximiza, restaura, move ou fecha uma janela |
| `inspect_ui` | Lê a tela em texto: botões, campos e textos com a posição. Primeira opção, antes do print |
| `act` | Executa vários passos em uma única chamada; o print final é opcional (`shot: true`) |
| `open_target` | Abre programa, arquivo, pasta, URL ou `ms-settings:` |
| `clipboard` | Lê e escreve na área de transferência |
| `system_info` | Resolução, monitores, cursor e janela ativa |

## Requisitos

- Windows 10 ou 11
- Python 3 instalado (python.org)
- .NET Framework 4.x (já vem no Windows), para compilar o auxiliar

## Instalação

```powershell
git clone https://github.com/splt5k/windows-desktop-mcp.git
```

```powershell
powershell -ExecutionPolicy Bypass -File .\windows-desktop-mcp\install.ps1
```

O script compila o auxiliar, roda um autoteste e mostra o comando de registro com os caminhos da sua máquina (Claude Code, Codex ou qualquer cliente MCP stdio). Depois de registrar, abra uma sessão nova no cliente.

## Uso

Peça em linguagem natural: "tire um print", "feche o Explorer da esquerda", "abra o Paint e desenhe uma casa".

`act` junta vários passos numa chamada só, o que reduz idas e voltas:

```json
{
  "steps": [
    {"open": "notepad"},
    {"wait_window": "Bloco de Notas", "timeout_ms": 8000},
    {"type": "Olá"},
    {"key": "ctrl+a"}
  ],
  "shot": true
}
```

Passos aceitos: `click_text` (clica pelo nome do botão, aba, link ou ícone; `nth` desempata; ícone sem nome continua pelo `click` com coordenadas), `wait_text` (espera o elemento aparecer), `wait_gone` (espera sumir), `wait_stable` (espera a janela parar de mudar), `click`, `move`, `drag`, `scroll`, `type`, `key`, `focus`, `window`, `open`, `clipboard_set`, `wait_window`, `wait_change` e `wait`. O título em `wait_window` depende do idioma do Windows. As coordenadas são pixels reais da tela. `click_text`, e `click` com `title` ou `hwnd`, recusam o clique se outra janela cobrir o ponto. `steps` também é aceito como texto JSON.

Em modo manual, [SKILL.md](./SKILL.md) traz as regras de uso para a IA.

### Comando direto, sem IA (experimental)

`scripts/fast.py` executa comandos simples em português (fechar, minimizar, maximizar ou focar Explorer, terminal, Chrome, Edge, Bloco de Notas e qualquer programa aberto, pelo nome do executável):

```powershell
python -I .\windows-desktop-mcp\scripts\fast.py --dry-run "minimiza o explorer da esquerda"
```

Se houver dúvida, ele não faz nada e sai com código 2.

## Limitações

- A velocidade percebida depende principalmente do tempo que o modelo leva para decidir.
- Mouse, teclado e foco são um só. Uma trava impede duas chamadas de ação ao mesmo tempo, mesmo vindas de clientes diferentes; a segunda espera até 5 s e depois retorna erro.
- Alguns programas (por exemplo, apps Electron) não expõem os botões para `inspect_ui`; use o print.
- Janelas abertas como administrador não recebem cliques de um servidor sem esse privilégio.

## Problemas comuns

- **Ferramentas não aparecem:** abra uma sessão nova no cliente.
- **`uia_helper` falso no autoteste:** rode `install.ps1` de novo e veja o erro do compilador.

## Licença

[MIT](./LICENSE): use, modifique e distribua à vontade, mantendo o aviso de licença.
