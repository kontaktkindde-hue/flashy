"""Anpassungen am Inhalt des Sticks: Windows-Antwortdatei, Linux-Persistenz,
Label-Korrektur in Bootkonfigurationen, erweitertes Label (autorun.inf + Symbol)."""
from __future__ import annotations

import os
import re
import shutil
from xml.sax.saxutils import escape

from .i18n import T

IANA_TO_WIN = {
    "Europe/Berlin": "W. Europe Standard Time", "Europe/Vienna": "W. Europe Standard Time",
    "Europe/Zurich": "W. Europe Standard Time", "Europe/Amsterdam": "W. Europe Standard Time",
    "Europe/Rome": "W. Europe Standard Time", "Europe/Stockholm": "W. Europe Standard Time",
    "Europe/Paris": "Romance Standard Time", "Europe/Brussels": "Romance Standard Time",
    "Europe/Madrid": "Romance Standard Time", "Europe/Copenhagen": "Romance Standard Time",
    "Europe/London": "GMT Standard Time", "Europe/Dublin": "GMT Standard Time",
    "Europe/Lisbon": "GMT Standard Time", "Europe/Warsaw": "Central European Standard Time",
    "Europe/Prague": "Central Europe Standard Time", "Europe/Budapest": "Central Europe Standard Time",
    "Europe/Athens": "GTB Standard Time", "Europe/Bucharest": "GTB Standard Time",
    "Europe/Helsinki": "FLE Standard Time", "Europe/Kiev": "FLE Standard Time",
    "Europe/Kyiv": "FLE Standard Time", "Europe/Istanbul": "Turkey Standard Time",
    "Europe/Moscow": "Russian Standard Time", "America/New_York": "Eastern Standard Time",
    "America/Chicago": "Central Standard Time", "America/Denver": "Mountain Standard Time",
    "America/Los_Angeles": "Pacific Standard Time", "America/Phoenix": "US Mountain Standard Time",
    "America/Toronto": "Eastern Standard Time", "America/Sao_Paulo": "E. South America Standard Time",
    "Asia/Tokyo": "Tokyo Standard Time", "Asia/Shanghai": "China Standard Time",
    "Asia/Kolkata": "India Standard Time", "Asia/Dubai": "Arabian Standard Time",
    "Australia/Sydney": "AUS Eastern Standard Time", "UTC": "UTC", "Etc/UTC": "UTC",
}

KEYBOARDS = {
    "de-DE": "0407:00000407", "de-AT": "0c07:00000407", "de-CH": "0807:00000807",
    "en-US": "0409:00000409", "en-GB": "0809:00000809", "fr-FR": "040c:0000040c",
    "es-ES": "0c0a:0000040a", "it-IT": "0410:00000410", "nl-NL": "0413:00020409",
    "pl-PL": "0415:00000415", "pt-BR": "0416:00000416", "tr-TR": "041f:0000041f",
    "ru-RU": "0419:00000419",
}


def _components(arch, body):
    return (f'    <component name="{body[0]}" processorArchitecture="{arch}" publicKeyToken="31bf3856ad364e35" '
            f'language="neutral" versionScope="nonSxS" '
            f'xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State" '
            f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n{body[1]}    </component>\n')


def _run_sync(cmds, tag="RunSynchronousCommand"):
    out = ""
    for i, c in enumerate(cmds, 1):
        out += (f'        <{tag} wcm:action="add">\n          <Order>{i}</Order>\n'
                f'          <Path>{escape(c)}</Path>\n        </{tag}>\n')
    return out


def autounattend(opts: dict, locale: dict | None) -> str | None:
    """Erzeugt eine autounattend.xml oder None, wenn keine Option aktiv ist."""
    bypass = opts.get("bypass_hw")
    no_online = opts.get("bypass_online")
    user = (opts.get("local_user") or "").strip()
    privacy = opts.get("no_privacy")
    regional = opts.get("regional") and locale
    no_bitlocker = opts.get("no_bitlocker")
    wtg = opts.get("wtg")
    if not any((bypass, no_online, user, privacy, regional, no_bitlocker, wtg)):
        return None

    passes = {"windowsPE": [], "specialize": [], "oobeSystem": []}
    for arch in ("amd64", "arm64", "x86"):
        if bypass and not wtg:
            keys = ["BypassTPMCheck", "BypassSecureBootCheck", "BypassRAMCheck", "BypassStorageCheck",
                    "BypassCPUCheck"]
            cmds = [f"reg add HKLM\\SYSTEM\\Setup\\LabConfig /v {k} /t REG_DWORD /d 1 /f" for k in keys]
            body = ("      <UserData>\n        <ProductKey>\n          <Key></Key>\n        </ProductKey>\n      </UserData>\n"
                    "      <RunSynchronous>\n" + _run_sync(cmds) + "      </RunSynchronous>\n")
            passes["windowsPE"].append(_components(arch, ("Microsoft-Windows-Setup", body)))
        if regional and locale.get("locale"):
            loc = locale["locale"]
            kb = locale.get("input") or KEYBOARDS.get(loc, "0409:00000409")
            body = (f"      <InputLocale>{escape(kb)}</InputLocale>\n      <SystemLocale>{escape(loc)}</SystemLocale>\n"
                    f"      <UserLocale>{escape(loc)}</UserLocale>\n")
            passes["oobeSystem"].append(_components(arch, ("Microsoft-Windows-International-Core", body)))

        spec_cmds = []
        if no_online:
            spec_cmds.append("reg add HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE "
                             "/v BypassNRO /t REG_DWORD /d 1 /f")
        if no_bitlocker:
            spec_cmds.append("reg add HKLM\\SYSTEM\\CurrentControlSet\\Control\\BitLocker "
                             "/v PreventDeviceEncryption /t REG_DWORD /d 1 /f")
        if wtg:
            spec_cmds += ["reg add HKLM\\SYSTEM\\CurrentControlSet\\Control\\Power /v HibernateEnabled /t REG_DWORD /d 0 /f",
                          "reg add \"HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Power\" "
                          "/v HiberbootEnabled /t REG_DWORD /d 0 /f"]
            passes["oobeSystem"].append(_components(arch, (
                "Microsoft-Windows-WinRE-RecoveryAgent", "      <UninstallWindowsRE>true</UninstallWindowsRE>\n")))
        if spec_cmds:
            body = "      <RunSynchronous>\n" + _run_sync(spec_cmds) + "      </RunSynchronous>\n"
            passes["specialize"].append(_components(arch, ("Microsoft-Windows-Deployment", body)))

        shell = ""
        oobe = ""
        if no_online or user:
            oobe += "        <HideOnlineAccountScreens>true</HideOnlineAccountScreens>\n"
            oobe += "        <HideWirelessSetupInOOBE>false</HideWirelessSetupInOOBE>\n"
        if privacy:
            oobe += "        <ProtectYourPC>3</ProtectYourPC>\n"
        if oobe:
            shell += f"      <OOBE>\n{oobe}      </OOBE>\n"
        if user:
            u = escape(re.sub(r'[\\/\[\]:;|=,+*?<>"@]', "", user)[:20].strip(" .") or "Benutzer")
            shell += ("      <UserAccounts>\n        <LocalAccounts>\n"
                      "          <LocalAccount wcm:action=\"add\">\n"
                      f"            <Name>{u}</Name>\n            <DisplayName>{u}</DisplayName>\n"
                      "            <Group>Administrators</Group>\n"
                      "            <Password>\n              <Value></Value>\n"
                      "              <PlainText>true</PlainText>\n            </Password>\n"
                      "          </LocalAccount>\n        </LocalAccounts>\n      </UserAccounts>\n")
            shell += ("      <FirstLogonCommands>\n" + _run_sync(
                [f"net user \"{u}\" /logonpasswordchg:yes", "net accounts /maxpwage:unlimited"],
                tag="SynchronousCommand").replace("<Path>", "<CommandLine>").replace("</Path>", "</CommandLine>")
                      + "      </FirstLogonCommands>\n")
        if regional and locale.get("iana_tz") in IANA_TO_WIN:
            shell += f"      <TimeZone>{IANA_TO_WIN[locale['iana_tz']]}</TimeZone>\n"
        elif regional and locale.get("win_tz"):
            shell += f"      <TimeZone>{escape(locale['win_tz'])}</TimeZone>\n"
        if shell:
            passes["oobeSystem"].append(_components(arch, ("Microsoft-Windows-Shell-Setup", shell)))

    xml = '<?xml version="1.0" encoding="utf-8"?>\n<unattend xmlns="urn:schemas-microsoft-com:unattend">\n'
    xml += "  <!-- Flashy -->\n"
    for name, comps in passes.items():
        if comps:
            xml += f'  <settings pass="{name}">\n' + "".join(comps) + "  </settings>\n"
    xml += "</unattend>\n"
    return xml


CFG_EXT = (".cfg", ".conf")


def _iter_cfgs(root):
    for dirpath, _, files in os.walk(root):
        for fn in files:
            if fn.lower().endswith(CFG_EXT):
                yield os.path.join(dirpath, fn)


def _edit(path, fn):
    try:
        with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
            txt = f.read()
    except OSError:
        return False
    new = fn(txt)
    if new != txt:
        with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(new)
        return True
    return False


def patch_labels(root: str, old: str, new: str, log) -> int:
    """Ersetzt das ISO-Label in Bootkonfigurationen, falls das neue Label abweicht."""
    if not old or old == new:
        return 0
    pairs = {old: new, old.replace(" ", r"\x20"): new.replace(" ", r"\x20"),
             old.replace(" ", "\\040"): new.replace(" ", "\\040")}
    pat_prefix = r"((?:CD)?LABEL=|archisolabel=|(?:--label|\s-l)\s+[\"']?|--label=|label=)"

    def fix(txt):
        names = "|".join(re.escape(o) for o in pairs)
        return re.sub(pat_prefix + f"({names})(?![A-Za-z0-9_-])", lambda m: m.group(1) + pairs[m.group(2)], txt)

    changed = sum(1 for p in _iter_cfgs(root) if _edit(p, fix))
    if changed:
        log(T("Volume-Label in {c} Bootkonfiguration(en) angepasst: '{o}' → '{n}'", "Volume label adjusted in {c} boot configuration(s): '{o}' → '{n}'", c=changed, o=old, n=new))
    return changed


def add_persistence(root: str, kind: str, log) -> int:
    """Ergänzt die Kernel-Parameter für Persistenz (Ubuntu: persistent, Debian: persistence)."""
    if kind == "casper":
        marker, param = "boot=casper", "persistent"
    else:
        marker, param = "boot=live", "persistence"

    def fix(txt):
        out = []
        for line in txt.splitlines(keepends=True):
            if param in line.split():
                pass
            elif marker in line:
                line = line.replace(marker, f"{marker} {param}", 1)
            elif kind == "casper":
                line = re.sub(r"^(\s*linux(?:efi|16)?\s+\S*/casper/\S+|\s*append\b(?=.*/casper/))", rf"\1 {param}", line,
                              count=1, flags=re.IGNORECASE)
            out.append(line)
        return "".join(out)

    changed = sum(1 for p in _iter_cfgs(root) if _edit(p, fix))
    log(T("Persistenz-Parameter '{p}' in {c} Bootkonfiguration(en) ergänzt.", "Persistence parameter '{p}' added to {c} boot configuration(s).", p=param, c=changed))
    return changed


def write_extended_label(root: str, label: str, log):
    label = "".join(c for c in str(label) if c.isprintable() and c not in "[]=;")[:32]
    icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "res", "flashy.ico")
    shutil.copyfile(icon, os.path.join(root, "autorun.ico"))
    with open(os.path.join(root, "autorun.inf"), "w", encoding="utf-16", newline="") as f:
        f.write(f"; Flashy\r\n[autorun]\r\nicon=autorun.ico\r\nlabel={label}\r\n")
    log(T("Erweitertes Label und Symbol geschrieben (autorun.inf).", "Extended label and icon written (autorun.inf)."))
