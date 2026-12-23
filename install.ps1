# Compila o auxiliar de UI Automation, testa o servidor e mostra como registrar.
# Não altera a configuração de nenhum cliente.
$ErrorActionPreference = 'Stop'
$scripts = Join-Path $PSScriptRoot 'scripts'
$server = Join-Path $scripts 'server.py'

# Python real (ignora o atalho da Microsoft Store, que não executa nada)
$python = $null
foreach ($nome in 'python', 'py') {
    $cmd = Get-Command $nome -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*\WindowsApps\*') {
        $python = & $cmd.Source -c "import sys; print(sys.executable)"
        if ($python) { break }
    }
}
if (-not $python) { throw 'Python 3 não encontrado. Instale de https://www.python.org/downloads/ e rode de novo.' }

$fw = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$csc = Join-Path $fw 'csc.exe'
if (Test-Path $csc) {
    & $csc /nologo /optimize /platform:x64 `
        "/out:$(Join-Path $scripts 'uia_helper.exe')" `
        "/r:$fw\WPF\UIAutomationClient.dll" `
        "/r:$fw\WPF\UIAutomationTypes.dll" `
        "/r:$fw\WPF\WindowsBase.dll" `
        "/r:System.Web.Extensions.dll" `
        (Join-Path $scripts 'uia_helper.cs')
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao compilar uia_helper.cs' }
    Write-Host 'uia_helper.exe compilado.'
} else {
    Write-Warning 'csc.exe não encontrado: inspect_ui usará o modo simplificado.'
}

& $python -I $server --selftest
if ($LASTEXITCODE -ne 0) { throw 'O autoteste do servidor falhou.' }

$p = $python.Replace('\', '\\')
$s = $server.Replace('\', '\\')
Write-Host @"

Pronto. Registre no cliente que você usa:

Claude Code:
  claude mcp add --scope user windows_desktop -- "$python" -I "$server"

Codex (~/.codex/config.toml):
  [mcp_servers.windows_desktop]
  command = "$p"
  args = ["-I", "$s"]

Outros clientes MCP (JSON):
  "windows_desktop": { "command": "$p", "args": ["-I", "$s"] }
"@
