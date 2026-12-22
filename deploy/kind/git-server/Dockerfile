# Read-only lab Git server over smart HTTP, standing in for GitHub until the project has a remote.
# Serves the bare repos mounted under /srv. (Same as the crypto-trading-platform lab.)
FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
RUN apk add --no-cache git git-daemon lighttpd
COPY lighttpd.conf /etc/lighttpd/git.conf
USER lighttpd
EXPOSE 8080
ENTRYPOINT ["lighttpd", "-D", "-f", "/etc/lighttpd/git.conf"]
