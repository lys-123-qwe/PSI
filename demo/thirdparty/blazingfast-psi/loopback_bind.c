/* Redirect INADDR_ANY binds to loopback for the PSI child process.
 *
 * The upstream alice binary always binds 0.0.0.0 when it is the listener.
 * With the TLS bridge in front, that would leave an unencrypted shortcut to
 * the protocol port.  LD_PRELOAD this shim for that child only; it rewrites
 * AF_INET bind(0.0.0.0) to bind(127.0.0.1) and leaves every other socket call
 * untouched.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <netinet/in.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>

typedef int (*bind_fn)(int, const struct sockaddr *, socklen_t);

static bind_fn real_bind = NULL;

int bind(int fd, const struct sockaddr *addr, socklen_t len) {
    if (real_bind == NULL) {
        real_bind = (bind_fn)dlsym(RTLD_NEXT, "bind");
        if (real_bind == NULL) {
            return -1;
        }
    }
    const char *enabled = getenv("PSI2P_BIND_LOOPBACK");
    if (enabled != NULL && strcmp(enabled, "1") == 0 && addr != NULL &&
        addr->sa_family == AF_INET && len >= (socklen_t)sizeof(struct sockaddr_in)) {
        struct sockaddr_in copy;
        memcpy(&copy, addr, sizeof(copy));
        if (copy.sin_addr.s_addr == htonl(INADDR_ANY)) {
            copy.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            return real_bind(fd, (const struct sockaddr *)&copy, (socklen_t)sizeof(copy));
        }
    }
    return real_bind(fd, addr, len);
}
