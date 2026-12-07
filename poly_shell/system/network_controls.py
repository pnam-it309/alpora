"""NetworkManager Wi-Fi connection and Mobile Hotspot controls for ALPORA."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

from ..adapters.base import SafeRunner
from ..core.state import ConfigError, atomic_json, read_object

_ALLOWED_EAP_METHODS = {"peap", "ttls", "tls"}
_ALLOWED_PHASE2_AUTHS = {"mschapv2", "pap", "gtc", "md5"}


def _validate_cert_path(raw_path, field: str) -> str:
    cleaned = _validate_nm_string(raw_path, field, max_len=512)
    if ".." in Path(cleaned).parts:
        raise ConfigError(f"{field} cannot contain '..' traversal segments")
    resolved = os.path.abspath(cleaned)
    if not os.path.isfile(resolved):
        raise ConfigError(f"{field} file not found: {resolved}")
    return resolved


def _has_control_chars(value: str) -> bool:
    return any(ord(c) < 32 or ord(c) == 127 for c in value)


def _validate_nm_string(value, field: str, *, allow_leading_dash: bool = False, max_len: int = 128) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{field} must be a string")
    if _has_control_chars(value):
        raise ConfigError(f"Invalid control character in {field}")
    cleaned = value.strip()
    if not cleaned:
        raise ConfigError(f"{field} cannot be empty")
    if not allow_leading_dash and cleaned.startswith("-"):
        raise ConfigError(f"Invalid {field}: cannot start with '-'")
    if len(cleaned) > max_len:
        raise ConfigError(f"{field} exceeds maximum length ({max_len})")
    return cleaned


def _default_command(args, *, check=True):
    result = SafeRunner.run([str(arg) for arg in args], timeout=5.0)
    if check and result.returncode:
        raise ConfigError((result.stderr or result.stdout).strip() or f"{args[0]} failed")
    return result


def hotspot_config(paths):
    target = paths.config / 'hotspot.json'
    if target.exists():
        try:
            data = read_object(target)
            if isinstance(data, dict):
                return {
                    'ssid': str(data.get('ssid', 'Alpora-Hotspot')),
                    'password': str(data.get('password', 'alporapassword')),
                }
        except Exception:
            pass
    return {'ssid': 'Alpora-Hotspot', 'password': 'alporapassword'}


def hotspot_status(paths, *, run_command=None):
    run_cmd = run_command or _default_command
    if not shutil.which('nmcli'):
        return {
            'hotspotAvailable': False,
            'hotspot': False,
            'hotspotSsid': 'Alpora-Hotspot',
            'hotspotPassword': 'alporapassword',
            'hotspotClients': 0,
        }
    cfg = hotspot_config(paths)
    is_active = False
    active_device = None
    try:
        res = run_cmd(['nmcli', '-t', '-f', 'NAME,TYPE,DEVICE', 'connection', 'show', '--active'], check=False)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                parts = line.strip().split(':')
                if len(parts) >= 3 and parts[1] in ('802-11-wireless', 'wifi'):
                    cname = parts[0]
                    if cname in ('Hotspot', cfg['ssid']):
                        is_active = True
                        active_device = parts[2]
                        break
                    mode_res = run_cmd(['nmcli', '-t', '-f', '802-11-wireless.mode', 'connection', 'show', cname], check=False)
                    if mode_res.returncode == 0 and 'ap' in mode_res.stdout.lower():
                        is_active = True
                        active_device = parts[2]
                        break
    except Exception:
        pass

    clients = 0
    if is_active and active_device:
        try:
            neigh = run_cmd(['ip', 'neigh', 'show', 'dev', active_device], check=False)
            if neigh.returncode == 0:
                clients = len([
                    entry for entry in neigh.stdout.splitlines()
                    if any(k in entry for k in ('REACHABLE', 'STALE', 'DELAY'))
                ])
        except (ConfigError, OSError):
            pass

    return {
        'hotspotAvailable': True,
        'hotspot': is_active,
        'hotspotSsid': cfg['ssid'],
        'hotspotPassword': cfg['password'],
        'hotspotClients': clients,
    }


def set_hotspot(paths, value, *, run_command=None, status_fn=None, write_json=None):
    run_cmd = run_command or _default_command
    get_status = status_fn or (lambda p: hotspot_status(p, run_command=run_cmd))
    save_json = write_json or atomic_json
    if not shutil.which('nmcli'):
        raise ConfigError('NetworkManager (nmcli) is required for Mobile Hotspot')
    cfg = hotspot_config(paths)

    if value and str(value).strip().startswith('{'):
        try:
            payload = json.loads(value)
            if not isinstance(payload, dict):
                raise ValueError
        except Exception as exc:
            raise ConfigError('Invalid hotspot configuration JSON') from exc

        if 'ssid' in payload:
            cfg['ssid'] = _validate_nm_string(payload['ssid'], 'Hotspot SSID', max_len=64)
        if 'password' in payload:
            pwd_raw = payload['password']
            if not isinstance(pwd_raw, str):
                raise ConfigError('Hotspot password must be a string')
            if _has_control_chars(pwd_raw):
                raise ConfigError('Invalid control character in hotspot password')
            pwd = pwd_raw.strip()
            if len(pwd) < 8:
                raise ConfigError('Hotspot password must be at least 8 characters')
            cfg['password'] = pwd
        save_json(paths.config / 'hotspot.json', cfg)
        if payload.get('active') is False:
            value = 'off'
        elif payload.get('active') is True:
            value = 'on'
        else:
            return

    current = get_status(paths)
    if value in ('toggle', None, ''):
        value = 'off' if current['hotspot'] else 'on'

    if value not in ('on', 'off'):
        raise ConfigError("Hotspot value must be 'on', 'off', or configuration JSON")

    if value == 'on':
        safe_ssid = _validate_nm_string(cfg['ssid'], 'Hotspot SSID', max_len=64)
        safe_pwd = _validate_nm_string(cfg['password'], 'Hotspot password', allow_leading_dash=True, max_len=128)
        run_cmd(['nmcli', 'radio', 'wifi', 'on'], check=False)
        chk = run_cmd(['nmcli', '-t', '-f', 'NAME', 'connection', 'show'], check=False)
        existing = [entry.strip() for entry in chk.stdout.splitlines() if entry.strip()]
        if 'Hotspot' in existing:
            run_cmd(['nmcli', 'connection', 'modify', 'Hotspot',
                     '802-11-wireless.ssid', safe_ssid,
                     '802-11-wireless-security.key-mgmt', 'wpa-psk',
                     '802-11-wireless-security.psk', safe_pwd,
                     '802-11-wireless.mode', 'ap',
                     '802-11-wireless.band', 'bg',
                     'ipv4.method', 'shared'])
            run_cmd(['nmcli', 'connection', 'up', 'Hotspot'])
        else:
            try:
                run_cmd(['nmcli', 'device', 'wifi', 'hotspot', 'ssid', safe_ssid, 'password', safe_pwd])
            except ConfigError:
                run_cmd(['nmcli', 'connection', 'add', 'type', 'wifi', 'con-name', 'Hotspot',
                         'autoconnect', 'no', 'ssid', safe_ssid,
                         '802-11-wireless.mode', 'ap', '802-11-wireless.band', 'bg',
                         'ipv4.method', 'shared',
                         'wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.psk', safe_pwd])
                run_cmd(['nmcli', 'connection', 'up', 'Hotspot'])
    elif value == 'off':
        chk = run_cmd(['nmcli', '-t', '-f', 'NAME,TYPE', 'connection', 'show', '--active'], check=False)
        if chk.returncode == 0:
            for entry in chk.stdout.splitlines():
                parts = entry.strip().split(':')
                if len(parts) >= 2 and parts[1] in ('802-11-wireless', 'wifi'):
                    cname = parts[0]
                    if cname in ('Hotspot', cfg['ssid']) and not cname.startswith('-'):
                        run_cmd(['nmcli', 'connection', 'down', cname], check=False)
                    else:
                        mode_res = run_cmd(['nmcli', '-t', '-f', '802-11-wireless.mode', 'connection', 'show', cname], check=False)
                        if mode_res.returncode == 0 and 'ap' in mode_res.stdout.lower():
                            run_cmd(['nmcli', 'connection', 'down', cname], check=False)


def connect_wifi(value, *, run_command=None):
    run_cmd = run_command or _default_command
    if not shutil.which('nmcli'):
        raise ConfigError('NetworkManager (nmcli) is required to connect to Wi-Fi')
    try:
        payload = json.loads(value) if isinstance(value, str) else value
        if not isinstance(payload, dict):
            raise ValueError
    except Exception as exc:
        raise ConfigError('Invalid Wi-Fi connect JSON payload') from exc

    ssid = _validate_nm_string(payload.get('ssid'), 'SSID', max_len=64)
    password = payload.get('password', '')
    if password is None:
        password = ''
    if not isinstance(password, str) or _has_control_chars(password):
        raise ConfigError('Invalid characters in Wi-Fi password')
    identity = payload.get('identity')
    hidden = payload.get('hidden', False)

    if identity is not None and identity != '':
        safe_identity = _validate_nm_string(identity, 'Wi-Fi identity', max_len=128)
        eap_method = str(payload.get('eapMethod') or 'peap').strip().lower()
        if eap_method not in _ALLOWED_EAP_METHODS:
            raise ConfigError(f'Unsupported EAP method: {eap_method}')
        phase2 = str(payload.get('phase2Auth') or 'mschapv2').strip().lower()
        if phase2 not in _ALLOWED_PHASE2_AUTHS:
            raise ConfigError(f'Unsupported Phase 2 authentication: {phase2}')

        raw_ca = payload.get('caCert') or ''
        ca_cert = _validate_cert_path(raw_ca, 'CA certificate') if str(raw_ca).strip() else ''

        eap_props = ['802-1x.eap', eap_method, '802-1x.identity', safe_identity]
        if eap_method == 'tls':
            client_cert = _validate_cert_path(payload.get('clientCert') or '', 'Client certificate')
            private_key = _validate_cert_path(payload.get('privateKey') or '', 'Private key')
            eap_props += ['802-1x.client-cert', client_cert, '802-1x.private-key', private_key]
            if password:
                eap_props += ['802-1x.private-key-password', password]
        else:
            if not password:
                raise ConfigError('Wi-Fi password cannot be empty for PEAP/TTLS')
            eap_props += ['802-1x.phase2-auth', phase2, '802-1x.password', password]

        if ca_cert:
            eap_props += ['802-1x.ca-cert', ca_cert]
        else:
            eap_props += ['802-1x.system-ca-certs', 'yes']

        chk = run_cmd(['nmcli', '-t', '-f', 'NAME', 'connection', 'show'], check=False)
        existing = [entry.strip() for entry in chk.stdout.splitlines() if entry.strip()]
        if ssid in existing:
            run_cmd(['nmcli', 'connection', 'modify', ssid, *eap_props])
        else:
            args = [
                'nmcli', 'connection', 'add', 'type', 'wifi',
                'con-name', ssid, 'ssid', ssid,
                'wifi-sec.key-mgmt', 'wpa-eap',
                *eap_props,
            ]
            run_cmd(args)
        run_cmd(['nmcli', 'connection', 'up', ssid])
        return {'success': True, 'ssid': ssid, 'eap': eap_method}

    args = ['nmcli', 'device', 'wifi', 'connect', ssid]
    if password:
        args += ['password', str(password)]
    if hidden:
        args += ['hidden', 'yes']
    run_cmd(args)
    return {'success': True, 'ssid': ssid}
