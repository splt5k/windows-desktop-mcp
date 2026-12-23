---
name: windows-desktop
description: >-
  Controla o desktop Windows real (captura de tela rapida via GDI+, janelas, UI Automation,
  mouse, teclado, atalhos do sistema, area de transferencia e abertura de apps/Configuracoes)
  atraves do servidor MCP local windows_desktop. Use quando o usuário pedir para ver a tela,
  tirar print, abrir/minimizar/maximizar/fechar janelas, clicar/digitar em aplicativos desktop,
  enviar atalhos do Windows ou alterar configuracoes pela interface.
---

# Controle do Desktop Windows (`windows_desktop`)

## 1. Regra de demanda e confirmacao proporcional
- Execute acoes na maquina **somente sob demanda do usuario** (nunca aja por conta propria sem pedido).
- Em acoes rotineiras e reversiveis pedidas pelo usuario (tirar print, abrir/focar/minimizar janela, navegar em apps, atalhos, ler tela, consultar configuracoes), execute direto sem pedir permissao a cada clique.
- Confirme **uma vez antes** apenas em acoes com risco de dano ou comprometimento: apagar arquivos, formatar, alterar credenciais/seguranca/firewall/UAC, enviar mensagens externas, compras, deploy ou producao.

- **Tarefas simultâneas:** mouse, teclado e foco são um só. Se um pedido for usar esses recursos enquanto outra tarefa ainda os usa, avise o usuário antes e execute uma de cada vez; o resto pode rodar em paralelo.

## 2. Roteamento rapido
- **Navegador (abas, sites com login):** se houver uma ferramenta de navegador dedicada, prefira-a.
- **Todo o resto do Windows (apps nativos, janelas, area de trabalho, atalhos, Configuracoes):** use o MCP `windows_desktop`.
- **Arquivos/processos puros:** combine com shell quando for mais direto e rapido do que clicar na interface.

## 3. Operacao de baixa latencia (modo voz / tempo real)
1. **Encadeie passos em uma unica chamada `act`:** ex. `open` -> `wait_window` -> `click` -> `type` -> `key` -> `wait_change` -> `shot: true`.
2. **Resolucao enxuta:** use `scale=0.5` (padrao). Suba para `0.8-1.0` apenas com `crop=[x0,y0,x1,y1]` para ler texto pequeno.
3. **Cliques exatos:** em telas densas, chame `inspect_ui` para obter o `center: [x, y]` exato do botao/campo em vez de estimar no olho.
4. **Espera inteligente:** prefira `wait_window` e `wait_change` a `wait` fixo.
5. **Ferramentas principais:** `screenshot`, `windows`, `window_control`, `inspect_ui`, `act`, `open_target`, `clipboard`, `system_info`.

## 4. Atalhos `ms-settings:` uteis
- Tela: `ms-settings:display` | Som: `ms-settings:sound` | Rede: `ms-settings:network`
- Bluetooth: `ms-settings:bluetooth` | Apps: `ms-settings:appsfeatures`
- Windows Update: `ms-settings:windowsupdate` | Privacidade: `ms-settings:privacy`

## 5. Instalação em outro computador
Veja o [README](./README.md): `install.ps1` compila o auxiliar e mostra o comando de registro de cada cliente.

## 6. Validação
```powershell
python -I scripts\server.py --selftest
```
