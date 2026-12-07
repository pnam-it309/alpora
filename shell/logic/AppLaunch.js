.pragma library

// Build transient systemd user service commands per https://systemd.io/DESKTOP_ENVIRONMENTS/
// Compatible with both Qt 6 QML V4 engine and Node.js test runners.

function utf8Bytes(text) {
    var str = String(text === undefined || text === null ? "" : text);
    var bytes = [];
    for (var i = 0; i < str.length; i++) {
        var code = str.charCodeAt(i);
        if (code >= 0xd800 && code <= 0xdbff && i + 1 < str.length) {
            var low = str.charCodeAt(i + 1);
            if (low >= 0xdc00 && low <= 0xdfff) {
                var cp = ((code - 0xd800) << 10) + (low - 0xdc00) + 0x10000;
                bytes.push(
                    0xf0 | (cp >> 18),
                    0x80 | ((cp >> 12) & 0x3f),
                    0x80 | ((cp >> 6) & 0x3f),
                    0x80 | (cp & 0x3f)
                );
                i++;
                continue;
            }
        }
        if (code >= 0xd800 && code <= 0xdfff) {
            bytes.push(0xef, 0xbf, 0xbd);
        } else if (code <= 0x7f) {
            bytes.push(code);
        } else if (code <= 0x7ff) {
            bytes.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f));
        } else {
            bytes.push(
                0xe0 | (code >> 12),
                0x80 | ((code >> 6) & 0x3f),
                0x80 | (code & 0x3f)
            );
        }
    }
    return bytes;
}

function _isSafeUnitByte(byteVal, index) {
    if (byteVal >= 0x41 && byteVal <= 0x5a) return true; // A-Z
    if (byteVal >= 0x61 && byteVal <= 0x7a) return true; // a-z
    if (byteVal >= 0x30 && byteVal <= 0x39) return true; // 0-9
    if (byteVal === 0x3a || byteVal === 0x5f) return true; // : _
    if (byteVal === 0x2e && index > 0) return true; // . kept except leading dot
    return false;
}

function escapeAppId(value) {
    var bytes = utf8Bytes(value);
    var out = "";
    for (var i = 0; i < bytes.length; i++) {
        var b = bytes[i];
        if (_isSafeUnitByte(b, i)) {
            out += String.fromCharCode(b);
        } else {
            var hex = b.toString(16);
            out += "\\x" + (hex.length < 2 ? "0" + hex : hex);
        }
    }
    return out;
}

function fallbackAppId(argv) {
    if (!argv || typeof argv.length !== "number" || argv.length === 0 || typeof argv === "string") {
        return "";
    }
    var first = String(argv[0] === undefined || argv[0] === null ? "" : argv[0]);
    var trimmed = first.replace(/\/+$/, "");
    var slashIdx = trimmed.lastIndexOf("/");
    var base = slashIdx >= 0 ? trimmed.slice(slashIdx + 1) : trimmed;
    var normalized = base.replace(/-/g, "_");
    return normalized.length > 0 ? escapeAppId(normalized) : "";
}

function resolveAppId(appId, argv) {
    var raw = String(appId === undefined || appId === null ? "" : appId).replace(/\.desktop$/, "");
    if (raw.length > 0) {
        return escapeAppId(raw);
    }
    var fallback = fallbackAppId(argv);
    return fallback.length > 0 ? fallback : "app";
}

function randomInstanceId() {
    var out = "";
    for (var i = 0; i < 8; i++) {
        out += Math.floor(Math.random() * 16).toString(16);
    }
    return out;
}

function unitName(launcherName, appId, argv, instanceId) {
    var launcher = String(launcherName === undefined || launcherName === null ? "" : launcherName);
    if (launcher.length === 0 || launcher.indexOf("-") >= 0) {
        throw new Error("Launcher name must be non-empty and dash-free: " + launcher);
    }
    var resolved = resolveAppId(appId, argv);
    var instance = (instanceId !== undefined && instanceId !== null && String(instanceId).length > 0)
        ? String(instanceId)
        : randomInstanceId();
    return "app-" + launcher + "-" + resolved + "@" + instance + ".service";
}

function buildCommand(options) {
    var opts = options || {};
    var rawArgv = opts.argv;
    if (!rawArgv || typeof rawArgv.length !== "number" || rawArgv.length === 0 || typeof rawArgv === "string") {
        return [];
    }
    var cmdArgs = [];
    for (var i = 0; i < rawArgv.length; i++) {
        cmdArgs.push(String(rawArgv[i]));
    }
    if (cmdArgs[0].length === 0) {
        return [];
    }

    var targetSlice = (opts.slice !== undefined && opts.slice !== null && String(opts.slice).length > 0)
        ? String(opts.slice)
        : "app.slice";
    var unit = unitName(
        opts.launcher !== undefined && opts.launcher !== null ? opts.launcher : "alpora",
        opts.appId || "",
        cmdArgs,
        opts.instanceId
    );

    var result = [
        "systemd-run",
        "--user",
        "--slice=" + targetSlice,
        "--collect",
        "--quiet",
        "--service-type=exec",
        "-p",
        "ExitType=cgroup"
    ];
    if (opts.workingDirectory !== undefined && opts.workingDirectory !== null && String(opts.workingDirectory).length > 0) {
        result.push("--working-directory=" + String(opts.workingDirectory));
    }
    result.push("--unit=" + unit, "--");
    for (var j = 0; j < cmdArgs.length; j++) {
        result.push(cmdArgs[j]);
    }
    return result;
}
