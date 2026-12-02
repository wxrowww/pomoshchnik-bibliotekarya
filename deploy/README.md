# Public site behind Nginx

The public address is `https://sverka-fsem.ru`. Python listens only on
`127.0.0.1:5673`; Nginx terminates HTTPS and forwards requests to it. The
desktop application keeps its own private loopback server on a free port.

1. Merge `site.env.example` into the server's existing `.env` or systemd
   environment. Preserve existing secrets and data.
2. Include `nginx/sverka-fsem.ru.proxy.conf` in the existing HTTPS
   `server { }` for this domain. Check for existing `location /` and
   `/socket.io/` blocks before including; replace those blocks if present.
3. Run `nginx -t`, then reload Nginx and restart the Python site service.
4. Check `https://sverka-fsem.ru/api/desktop/version?platform=windows` and
   `https://sverka-fsem.ru/desktop/download` after deployment.

The published server currently needs the new `web.py`, `payments_core.py` and installer from
`desktop_app/build/site-update-<web version>.zip`. Building that archive does
not deploy it. Keep `.env`, `data/users.json`, library files and keys on the
server; do not replace them with local preview data.
