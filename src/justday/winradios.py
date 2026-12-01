"""Wi‑Fi и Bluetooth на Windows для тех же листов островка, что на Linux дают links.py и radios.py.

Кнопка Bluetooth в островке на Windows открывала Параметры, а он просил своё меню внутри островка
(30 нояб.). Ответы — те же JSON, что у linux-скриптов, поэтому QML не знает, на какой он системе.

Питание радио — через WinRT Windows.Devices.Radios: это то же, что переключатель в центре
уведомлений, и прав администратора не просит (netsh interface set — просит). WinRT из Python без
пакетов не достать, поэтому идёт Windows PowerShell 5.1: в нём WinRT есть, а в pwsh 7 — нет.
Сети — netsh: его подписи переведены на язык Windows, поэтому берём только то, что не переводится
(«SSID N :», проценты), а не слова вроде «Signal».
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

_WINRT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
  $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
[Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType = WindowsRuntime] | Out-Null
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
"""


def _ps(script: str, timeout: int = 20) -> str:
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n" + script],
                           capture_output=True, timeout=timeout)
        return r.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _netsh(*args: str) -> str:
    try:
        r = subprocess.run(["netsh", "wlan", *args], capture_output=True, timeout=15)
        return r.stdout.decode("oem", "replace")  # netsh пишет в кодировке консоли (cp866 на русской Windows)
    except (OSError, subprocess.SubprocessError):
        return ""


def links() -> dict:
    out = _ps(_WINRT + r"""
$p = Get-NetConnectionProfile -ErrorAction SilentlyContinue | Select-Object -First 1
$a = if ($p) { Get-NetAdapter -InterfaceIndex $p.InterfaceIndex -ErrorAction SilentlyContinue }
@{ net = [bool]$p; wifiAdapter = [bool]($a -and $a.PhysicalMediaType -match '802\.11'); name = "$($p.Name)"
   has_wifi = [bool]($radios | Where-Object { $_.Kind -eq 'WiFi' }); has_bt = [bool]($radios | Where-Object { $_.Kind -eq 'Bluetooth' })
   wifi = [bool]($radios | Where-Object { $_.Kind -eq 'WiFi' -and $_.State -eq 'On' })
   bt = [bool]($radios | Where-Object { $_.Kind -eq 'Bluetooth' -and $_.State -eq 'On' }) } | ConvertTo-Json -Compress
""")
    try:
        o = json.loads(out)
    except ValueError:
        return {"net": False, "kind": "", "name": "", "vpn": "", "bt": False, "wifi": False}
    kind = "wifi" if o.get("wifiAdapter") else "ethernet" if o.get("net") else ""
    return {"net": bool(o.get("net")), "kind": kind, "name": o.get("name", "") if kind == "wifi" else "",
            "vpn": "", "bt": bool(o.get("bt")), "wifi": bool(o.get("wifi")),
            "has_wifi": bool(o.get("has_wifi")), "has_bt": bool(o.get("has_bt"))}


def power(kind: str, on: bool) -> dict:
    """kind: WiFi | Bluetooth."""
    out = _ps(_WINRT + f"""
Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
$r = $radios | Where-Object {{ $_.Kind -eq '{kind}' }} | Select-Object -First 1
if (-not $r) {{ 'none' }} else {{ Await ($r.SetStateAsync('{"On" if on else "Off"}')) ([Windows.Devices.Radios.RadioAccessStatus]) }}
""")
    return {"ok": out.endswith("Allowed"), "result": out[-40:]}


def _saved() -> set[str]:
    # «    All User Profile     : Дом» — подпись переведена, но строка профиля всегда с отступом и « : »
    return {m.group(1).strip() for m in re.finditer(r"^ {4}\S.*?\s:\s(.+)$", _netsh("show", "profiles"), re.M)}


def _connected() -> str:
    m = re.search(r"^\s+SSID\s+:\s(.+)$", _netsh("show", "interfaces"), re.M)
    return m.group(1).strip() if m else ""


def parse_networks(text: str) -> list[dict]:
    nets: list[dict] = []
    for block in re.split(r"^SSID \d+ : ", text, flags=re.M)[1:]:
        lines = block.splitlines()
        name = lines[0].strip()
        if not name:
            continue  # скрытая сеть: без имени к ней не подключиться из списка
        sig = re.search(r"(\d+)%", block)
        auth = lines[2].split(":", 1)[-1].strip().lower() if len(lines) > 2 else ""  # вторая строка блока — проверка подлинности
        nets.append({"name": name, "signal": int(sig.group(1)) if sig else 0,
                     "lock": auth not in ("open", "открытая", "открыть", "")})
    return nets


def wifi_list() -> dict:
    saved, now = _saved(), _connected()
    items = {}
    for n in parse_networks(_netsh("show", "networks", "mode=bssid")):
        if n["name"] not in items or n["signal"] > items[n["name"]]["signal"]:
            items[n["name"]] = {"id": n["name"], **n, "saved": n["name"] in saved, "on": n["name"] == now}
    return {"items": sorted(items.values(), key=lambda i: (not i["on"], not i["saved"], -i["signal"]))}


_OPEN_PROFILE = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1"><name>{n}</name>
<SSIDConfig><SSID><name>{n}</name></SSID></SSIDConfig><connectionType>ESS</connectionType><connectionMode>manual</connectionMode>
<MSM><security><authEncryption><authentication>open</authentication><encryption>none</encryption><useOneX>false</useOneX>
</authEncryption></security></MSM></WLANProfile>"""


def wifi_up(ssid: str) -> dict:
    """К сохранённой или открытой сети. Пароль от новой сети вводит человек в Параметрах: мы его не видим."""
    if ssid not in _saved():
        net = next((n for n in parse_networks(_netsh("show", "networks")) if n["name"] == ssid), None)
        if not net or net["lock"]:
            return {"ok": False, "need_password": True}
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "open.xml"
            f.write_text(_OPEN_PROFILE.format(n=escape(ssid)), encoding="utf-8")
            _netsh("add", "profile", f"filename={f}", "user=current")
    out = _netsh("connect", f"name={ssid}")
    return {"ok": bool(out) and "error" not in out.lower() and "ошибка" not in out.lower()}


def bt_list() -> dict:
    out = _ps(r"""
$d = Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -match '^(BTHENUM|BTHLE)\\DEV_' }
@($d | ForEach-Object {
  $c = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{83DA6326-97A6-4088-9453-A1923F573B29} 15' -ErrorAction SilentlyContinue).Data
  @{ id = $_.InstanceId; name = $_.FriendlyName; on = [bool]$c } }) | ConvertTo-Json -Compress
""")
    try:
        got = json.loads(out or "[]")
    except ValueError:
        got = []
    items = got if isinstance(got, list) else [got]
    return {"items": sorted(items, key=lambda i: (not i.get("on"), i.get("name", "")))}


def main(args: list[str]) -> dict:
    cmd, arg = [*args, "", ""][:2]
    if cmd == "links":
        return links()
    if cmd == "wifi":
        return wifi_list()
    if cmd == "bt":
        return bt_list()
    if cmd == "wifi-up":
        return wifi_up(arg)
    if cmd in ("wifi-power", "bt-power"):
        return power("WiFi" if cmd == "wifi-power" else "Bluetooth", arg == "on")
    if cmd in ("bt-up", "bt-down"):
        # ponytail: подключить сопряжённое устройство у Windows нет открытого API (только через
        # недокументированные службы); пока это делают Параметры, лист их и открывает.
        return {"ok": False, "need_settings": True}
    return {"ok": False, "error": f"не знаю {cmd}"}
