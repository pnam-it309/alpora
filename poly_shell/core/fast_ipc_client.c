/*
 * Fast IPC Client for ALPORA Poly Shell
 * Connects to the PolyShellDaemon Unix Domain Socket and exchanges JSON in <1ms.
 */

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

#define BUFFER_SIZE 65536
#define DEFAULT_TIMEOUT_SEC 2

static void print_usage(const char *prog_name) {
    fprintf(stderr, "Usage:\n");
    fprintf(stderr, "  %s <action> [json_params]   e.g. %s audio.set_volume '{\"percent\": 80}'\n", prog_name, prog_name);
    fprintf(stderr, "  %s <raw_json>               e.g. %s '{\"action\":\"audio.toggle_mute\"}'\n", prog_name, prog_name);
}

static int check_snprintf(int written, size_t max_len) {
    return (written >= 0 && (size_t)written < max_len) ? 0 : -1;
}

static int has_line_break(const char *text) {
    return strchr(text, '\n') != NULL || strchr(text, '\r') != NULL;
}

static int get_socket_path(char *out_path, size_t max_len) {
    const char *env_sock = getenv("POLY_SHELL_SOCK");
    if (env_sock && env_sock[0] != '\0') {
        if (strchr(env_sock, ':') == NULL) {
            if (check_snprintf(snprintf(out_path, max_len, "%s", env_sock), max_len) != 0) {
                fprintf(stderr, "poly-ipc-fast: POLY_SHELL_SOCK path exceeds maximum length\n");
                return -1;
            }
            return 0;
        }
    }

    const char *xdg_runtime = getenv("XDG_RUNTIME_DIR");
    if (xdg_runtime && xdg_runtime[0] != '\0') {
        if (check_snprintf(snprintf(out_path, max_len, "%s/poly-shell/ipc.sock", xdg_runtime), max_len) != 0) {
            fprintf(stderr, "poly-ipc-fast: XDG_RUNTIME_DIR socket path exceeds maximum length\n");
            return -1;
        }
        return 0;
    }

    uid_t uid = getuid();
    if (check_snprintf(snprintf(out_path, max_len, "/run/user/%u/poly-shell/ipc.sock", (unsigned int)uid), max_len) != 0) {
        fprintf(stderr, "poly-ipc-fast: default socket path exceeds maximum length\n");
        return -1;
    }
    return 0;
}

static const char *skip_ws(const char *p) {
    while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r') {
        p++;
    }
    return p;
}

static const char *parse_json_string(const char *p, char *out, size_t out_cap) {
    if (*p != '"') {
        return NULL;
    }
    p++;
    size_t len = 0;
    while (*p != '\0') {
        if (*p == '\\') {
            p++;
            if (*p == '\0') {
                return NULL;
            }
            if (out != NULL && len + 1 < out_cap) {
                out[len++] = *p;
            }
            p++;
        } else if (*p == '"') {
            if (out != NULL && out_cap > 0) {
                out[len < out_cap ? len : out_cap - 1] = '\0';
            }
            return p + 1;
        } else {
            if (out != NULL && len + 1 < out_cap) {
                out[len++] = *p;
            }
            p++;
        }
    }
    return NULL;
}

static const char *skip_json_value(const char *p) {
    p = skip_ws(p);
    if (*p == '"') {
        return parse_json_string(p, NULL, 0);
    }
    if (*p == '{' || *p == '[') {
        int depth = 0;
        while (*p != '\0') {
            if (*p == '"') {
                p = parse_json_string(p, NULL, 0);
                if (p == NULL) {
                    return NULL;
                }
                continue;
            }
            if (*p == '{' || *p == '[') {
                depth++;
            } else if (*p == '}' || *p == ']') {
                depth--;
                if (depth == 0) {
                    return p + 1;
                }
            }
            p++;
        }
        return NULL;
    }
    while (*p != '\0' && *p != ',' && *p != '}' && *p != ']' &&
           *p != ' ' && *p != '\t' && *p != '\r' && *p != '\n') {
        p++;
    }
    return p;
}

static int inspect_top_level_json(
    const char *line,
    char *out_id,
    size_t out_id_cap,
    int *out_has_id,
    int *out_id_is_null,
    int *out_success
) {
    if (out_id && out_id_cap > 0) {
        out_id[0] = '\0';
    }
    *out_has_id = 0;
    *out_id_is_null = 0;
    *out_success = -1;

    const char *p = skip_ws(line);
    if (*p != '{') {
        return -1;
    }
    p++;
    for (;;) {
        p = skip_ws(p);
        if (*p == '}') {
            return 0;
        }
        if (*p == ',') {
            p = skip_ws(p + 1);
        }
        if (*p == '}') {
            return 0;
        }
        char key[64];
        p = parse_json_string(p, key, sizeof(key));
        if (p == NULL) {
            return -1;
        }
        p = skip_ws(p);
        if (*p != ':') {
            return -1;
        }
        p = skip_ws(p + 1);
        if (strcmp(key, "id") == 0) {
            *out_has_id = 1;
            if (*p == '"') {
                p = parse_json_string(p, out_id, out_id_cap);
            } else if (strncmp(p, "null", 4) == 0) {
                *out_id_is_null = 1;
                p += 4;
            } else {
                p = skip_json_value(p);
            }
        } else if (strcmp(key, "success") == 0) {
            if (strncmp(p, "true", 4) == 0) {
                *out_success = 1;
                p += 4;
            } else if (strncmp(p, "false", 5) == 0) {
                *out_success = 0;
                p += 5;
            } else {
                p = skip_json_value(p);
            }
        } else {
            p = skip_json_value(p);
        }
        if (p == NULL) {
            return -1;
        }
    }
}

static int is_matching_response(const char *line, const char *expected_id, int has_expected_id, int *out_rc) {
    char resp_id[128];
    int has_id = 0;
    int id_is_null = 0;
    int success = -1;
    if (inspect_top_level_json(line, resp_id, sizeof(resp_id), &has_id, &id_is_null, &success) != 0) {
        return 0;
    }
    if (success < 0) {
        return 0;
    }
    if (has_expected_id) {
        int id_matches = (has_id && !id_is_null && strcmp(resp_id, expected_id) == 0);
        int null_error = (id_is_null && success == 0);
        if (!id_matches && !null_error) {
            return 0;
        }
    }
    *out_rc = (success == 1) ? 0 : 1;
    return 1;
}

int main(int argc, char *argv[]) {
    if (argc < 2) {
        print_usage(argv[0]);
        return 2;
    }

    char sock_path[sizeof(((struct sockaddr_un *)0)->sun_path)];
    if (get_socket_path(sock_path, sizeof(sock_path)) != 0) {
        return 2;
    }

    char payload_buf[BUFFER_SIZE];
    char expected_id[128] = "cli";
    int has_expected_id = 1;

    if (argc == 2 && argv[1][0] == '{') {
        if (has_line_break(argv[1])) {
            fprintf(stderr, "poly-ipc-fast: raw JSON must be single-line (no CR/LF)\n");
            return 2;
        }
        int req_has_id = 0;
        int req_id_null = 0;
        int req_success = -1;
        if (inspect_top_level_json(argv[1], expected_id, sizeof(expected_id), &req_has_id, &req_id_null, &req_success) == 0 &&
            req_has_id && !req_id_null && expected_id[0] != '\0') {
            has_expected_id = 1;
        } else {
            expected_id[0] = '\0';
            has_expected_id = 0;
        }
        if (check_snprintf(snprintf(payload_buf, sizeof(payload_buf), "%s\n", argv[1]), sizeof(payload_buf)) != 0) {
            fprintf(stderr, "poly-ipc-fast: raw JSON payload exceeds buffer size\n");
            return 2;
        }
    } else {
        /* Build payload with JSON-escaped action */
        char escaped_action[1024];
        size_t esc_i = 0;
        size_t i = 0;
        for (; argv[1][i] != '\0'; i++) {
            if (esc_i + 6 >= sizeof(escaped_action)) {
                fprintf(stderr, "poly-ipc-fast: action name exceeds maximum length\n");
                return 2;
            }
            unsigned char c = (unsigned char)argv[1][i];
            if (c == '"' || c == '\\') {
                escaped_action[esc_i++] = '\\';
                escaped_action[esc_i++] = (char)c;
            } else if (c == '\n') {
                escaped_action[esc_i++] = '\\';
                escaped_action[esc_i++] = 'n';
            } else if (c == '\r') {
                escaped_action[esc_i++] = '\\';
                escaped_action[esc_i++] = 'r';
            } else if (c == '\t') {
                escaped_action[esc_i++] = '\\';
                escaped_action[esc_i++] = 't';
            } else if (c >= 0x20) {
                escaped_action[esc_i++] = (char)c;
            }
        }
        escaped_action[esc_i] = '\0';

        if (argc == 2) {
            if (check_snprintf(
                    snprintf(payload_buf, sizeof(payload_buf),
                             "{\"id\":\"cli\",\"action\":\"%s\",\"params\":{}}\n", escaped_action),
                    sizeof(payload_buf)) != 0) {
                fprintf(stderr, "poly-ipc-fast: payload exceeds buffer size\n");
                return 2;
            }
        } else {
            const char *params = argv[2];
            if (has_line_break(params)) {
                fprintf(stderr, "poly-ipc-fast: params must not contain CR/LF\n");
                return 2;
            }
            if (params[0] == '\0') {
                params = "{}";
            }
            if (check_snprintf(
                    snprintf(payload_buf, sizeof(payload_buf),
                             "{\"id\":\"cli\",\"action\":\"%s\",\"params\":%s}\n", escaped_action, params),
                    sizeof(payload_buf)) != 0) {
                fprintf(stderr, "poly-ipc-fast: payload with params exceeds buffer size\n");
                return 2;
            }
        }
    }

    int sock_fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (sock_fd < 0) {
        perror("socket");
        return 1;
    }

    /* Set socket timeout */
    struct timeval timeout;
    timeout.tv_sec = DEFAULT_TIMEOUT_SEC;
    timeout.tv_usec = 0;
    setsockopt(sock_fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
    setsockopt(sock_fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (check_snprintf(snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", sock_path), sizeof(addr.sun_path)) != 0) {
        fprintf(stderr, "poly-ipc-fast: socket path exceeds sun_path limit\n");
        close(sock_fd);
        return 2;
    }

    if (connect(sock_fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        fprintf(stderr, "poly-ipc-fast: cannot connect to %s: %s\n", sock_path, strerror(errno));
        close(sock_fd);
        return 1;
    }

    /* Send payload */
    size_t len = strlen(payload_buf);
    size_t total_sent = 0;
    while (total_sent < len) {
        ssize_t sent = write(sock_fd, payload_buf + total_sent, len - total_sent);
        if (sent <= 0) {
            perror("poly-ipc-fast write error");
            close(sock_fd);
            return 1;
        }
        total_sent += (size_t)sent;
    }

    /* Read NDJSON frames, skipping interleaved push broadcasts */
    char resp_buf[BUFFER_SIZE];
    size_t buffered = 0;

    for (;;) {
        char *nl = memchr(resp_buf, '\n', buffered);
        while (nl != NULL) {
            size_t line_len = (size_t)(nl - resp_buf);
            *nl = '\0';
            int rc = 0;
            if (is_matching_response(resp_buf, expected_id, has_expected_id, &rc)) {
                fputs(resp_buf, stdout);
                fputc('\n', stdout);
                fflush(stdout);
                close(sock_fd);
                return rc;
            }
            size_t remaining = buffered - (line_len + 1);
            if (remaining > 0) {
                memmove(resp_buf, nl + 1, remaining);
            }
            buffered = remaining;
            nl = memchr(resp_buf, '\n', buffered);
        }

        if (buffered >= sizeof(resp_buf) - 1) {
            fprintf(stderr, "poly-ipc-fast: response line exceeds buffer size\n");
            close(sock_fd);
            return 1;
        }

        ssize_t n = read(sock_fd, resp_buf + buffered, sizeof(resp_buf) - 1 - buffered);
        if (n < 0 && errno == EINTR) {
            continue;
        }
        if (n <= 0) {
            break;
        }
        buffered += (size_t)n;
    }

    close(sock_fd);

    if (buffered > 0) {
        resp_buf[buffered] = '\0';
        int rc = 0;
        if (is_matching_response(resp_buf, expected_id, has_expected_id, &rc)) {
            fputs(resp_buf, stdout);
            fputc('\n', stdout);
            fflush(stdout);
            return rc;
        }
    }

    fprintf(stderr, "poly-ipc-fast: empty or unmatched response from server\n");
    return 1;
}
