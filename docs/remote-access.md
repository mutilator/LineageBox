# Reaching LineageBox by name, HTTPS, and from outside

Out of the box LineageBox is a home-network service at `http://<address>:8000`, with no sign-in. This page covers giving
it a name, serving it over HTTPS, and reaching it from outside the house.

Everything here can be set on the **Settings** page, under **Address and HTTPS**. The `.env` settings only give the
starting values. The quickest way is a free address (below). A name from a domain of your own works too, with a
certificate you give LineageBox or a reverse proxy in front: the rest of this page.

## A free address and its certificate

![Settings, Address and HTTPS: 1 a free address, 2 from outside the house too or the home network only, 3 Get a free address](screenshots/free-address.png)

**Settings → Address and HTTPS → Get a free address** gives this LineageBox a name of its own, such as
`maple-river.ourplace.here`, and a certificate browsers trust. Passkeys, Sign in with Google and the phone app
need both. There is nothing to sign up for and no account:

- ourplace.here, run by LineageBox's project, gives the name and points it at your house. Let's Encrypt signs the
  certificate after checking a record that ourplace.here publishes for it. The certificate's key is made on this
  machine and never leaves it (`data/certs/<name>.crt` and `.key`). Your photos never go through ourplace.here.
- **From outside the house too:** the name leads to your house's public address. Family accounts must be on, so that
  everyone signs in. Then forward a port on your router to this machine (443 to LineageBox's port, usually 8000), and
  press **Check from the internet**. That check, and Sign in with Google through ourplace.here, need the port from
  outside to be 443, 8443 or one from 8000 to 8099. LineageBox tells ourplace.here when the house's address changes (it
  looks every 5 minutes).
- **The home network only:** the name leads to this machine's address at home, and nothing is opened to the
  internet. Some routers drop DNS answers that hold a home-network address ("DNS rebinding protection", on by default
  in OpenWrt and Fritz!Box): allow `ourplace.here` there. Set **Port** to the one you open LineageBox on (8000 unless
  you changed it): the field starts at 443.
- If Let's Encrypt is busy, LineageBox waits and asks again. If it still can't sign, the name is kept, and LineageBox
  tries again by itself within ten minutes (or press **Get the certificate**).
- LineageBox renews the certificate by itself, a month before it ends. If that doesn't work it tries again every few
  hours, Status and Settings say why, and admins get an alert when three weeks are left.
- With no certificate set and no reverse proxy, LineageBox serves HTTPS with the new certificate at once. Behind a
  reverse proxy, point the proxy at the two files instead; each renewal replaces them.
- A name for from outside the house too becomes the address from outside if none is set, and **Make it the main
  address** moves signing in to it from another name. A home-network name does neither: set it yourself, such as
  `https://<name>.ourplace.here:8000`, as **Address from outside** under **Settings → Family accounts → Sign-in**
  before using passkeys. Passkeys belong to the name they were made on, so each person makes a new one from an
  invite link.
  Sign in with Google needs `https://<name>/auth/google/callback` added to the Google client's redirect URIs.
- **Show names to choose from** offers a few free names to pick; otherwise one is given at random. Names are two
  plain words, easy to say on the phone. **Choose a different name** later gets the new name and its certificate
  first, then puts it in the old one's place (host names, the address from outside, HTTPS, Google sign-in) and
  gives the old one up. If the old one was the address from outside, passkeys must be made again.
- The page shows one way at a time: **a free address** or **a name of your own** (with its certificate and
  reverse proxy). Choosing the free address with no reverse proxy has LineageBox serve its certificate.
- Names are random words, because every certificate is in public logs. A name is never given to anyone else. One whose
  server hasn't checked in for 90 days stops working until it does. **Give it up** ends it for good, and clears the
  settings that go by it: its host name, the address from outside, HTTPS with its certificate and Google sign-in through
  ourplace.here. If that would leave no admin a way to sign in, LineageBox asks for a
  [code for signing in at home](family-accounts.md#signing-in-at-home-without-the-internet) first. The
  [terms](https://lineagebox.com/terms/) and [privacy](https://lineagebox.com/privacy/) pages say what ourplace.here
  keeps.
- The name, its key and the Let's Encrypt account are kept in the catalog, so its backups bring them back. Keep
  backups as private as the photos. A backup running on a second machine, in another house, takes the name from the
  first: LineageBox takes it back and tells admins.
- `[address] service` in the config names another such service (a fork's), or `""` to not offer one.

## Who LineageBox answers

Without [family accounts](family-accounts.md), LineageBox only answers:

- clients on private networks (10.x, 172.16–31.x, 192.168.x, loopback and their IPv6 equivalents). `ALLOWED_NETWORKS`
  in `.env` narrows that;
- requests made by address, or by a name only a home network can have (`nas`, `photos.lan`, `nas.local`,
  `*.home.arpa`).

Any other name is refused. This stops DNS rebinding, a trick in which a website points its own name at your server so
that its page can read LineageBox through your browser.

To use a name of your own, such as one for HTTPS with a real certificate, list it under **Address and HTTPS → Host
names**: `photos.example.com`, or `*.example.com` for every name under it. `ALLOWED_HOSTS` in `.env` gives the starting
list. The page won't save a list that leaves out the name you opened it by, so you can't lock yourself out.

[Passkeys](family-accounts.md#passkeys-signing-in-without-google) need the name listed exactly, and no `*` name in the
list: a passkey belongs to one name, and browsers use it only there, over HTTPS with a certificate they trust.

## HTTPS with a reverse proxy (recommended)

Caddy, Traefik, nginx, Nginx Proxy Manager and NAS reverse proxies handle certificates and their renewal. With Caddy:

```
photos.example.com {
    reverse_proxy 192.168.1.5:8000
}
```

Every request then comes from the proxy. Set **Reverse proxy** on the Settings page (or `TRUSTED_PROXIES`) to the
proxy's own address (e.g. `192.168.1.5`, or the proxy container's address such as `172.18.0.3`). LineageBox then checks
the client named in the proxy's `X-Forwarded-For` header, and reads `X-Forwarded-Proto` to know the page is on HTTPS.

Give the proxy's own address rather than a whole Docker network where you can. Connections that Docker relays (from
the machine itself, and every connection under Docker Desktop on Windows or macOS) reach LineageBox from the Docker
network's gateway, so a whole network such as `172.18.0.0/16` would also believe whatever those connections claim.
For the same reason, under Docker Desktop every visitor looks like the home network: keep family accounts on there if
the port can be reached from outside.

The proxy must send both headers. Caddy, Traefik and Nginx Proxy Manager do by default. Plain nginx needs:

```nginx
location / {
    proxy_pass http://192.168.1.5:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 0;          # uploads of large videos
    proxy_request_buffering off;
    proxy_buffering off;             # videos play while they download
}
```

**Set the reverse proxy on the Settings page.** Without it, LineageBox checks the proxy's own private address, so it
answers everyone the proxy lets in. That includes the whole internet, if the proxy faces it.

## HTTPS without a proxy

LineageBox can serve HTTPS itself from a certificate and its private key, as PEM files. On **Settings → Address and
HTTPS**, press **a name of your own** where the page asks how people reach this server; then, under **HTTPS certificate**,
either:

- give their paths as the container sees them. The catalog folder is `/data`, so files put in `data/certs/` on this
  machine are at `/data/certs/fullchain.pem` and `/data/certs/privkey.pem`;
- or upload them from your browser. They are kept in `data/certs/`.

Before using them, the page checks that the key belongs to the certificate and that the certificate hasn't expired. It
also shows which names the certificate is for and when it runs out. The web server then restarts, and the page moves to
the same address with `https://`.

- Use the full chain (`fullchain.pem`), not just the site's own certificate.
- While HTTPS is on, `http://` addresses don't open. For `https://photos.example.com` without a port, set `PORT=443`.
- A renewed certificate written over the same files (by certbot, acme.sh or a NAS) is picked up within a minute. The
  web server restarts by itself.
- If the certificate can't be loaded (it was deleted, or replaced by a broken file), LineageBox serves plain HTTP and
  says why on the Settings and Status pages.
- To turn HTTPS off without the page: `docker compose exec web python -m lineagebox https off`. Without `off`, the
  command shows the certificate in use.

`TLS_CERT` and `TLS_KEY` in `.env` set a certificate from the start.

## From outside your home

Without family accounts LineageBox has no sign-in, so **don't open it to the internet as it is**. Either:

- **use a VPN** (WireGuard, Tailscale and the like). LineageBox then sees a private address, as at home; or
- **turn on [family accounts](family-accounts.md)**. Everyone then signs in, at home too, and each relative sees only
  their own part of the family. Put a reverse proxy with a real certificate in front (above), and forward your router's
  port 443 to the proxy.

With family accounts on, LineageBox adds the protections a public site needs: sign-in rate limits, security headers,
HSTS over HTTPS, and private caching for photos. [Access control](access-control.md) has the details.

## The app on a phone needs HTTPS

Phones install a website as an app (an icon on the home screen, the share sheet's way to Upload) only over HTTPS with
a certificate they trust, or on the machine itself. So LineageBox can be installed on a phone once it is reached over
HTTPS by a name (above); over plain `http://<address>:8000` at home the site works as always, and simply isn't offered
for installing. A self-signed certificate isn't enough: phones refuse to install a site with one. The same goes for a
photo frame keeping its screen on by itself (the Wake Lock API).

## Photo frames away from home

A photo frame's device link (Settings → Photo frames, [family accounts](family-accounts.md#photo-frames-device-links))
works only on the home network unless **Only on the home network** is unticked when it is made. Such a link, for a
frame in another house, uses the address from outside (`public_url`, on the Family accounts page), so that address must
reach LineageBox (a reverse proxy, above). Without family accounts, LineageBox answers only the home network, links
included. A Home Assistant dashboard shows a frame in a Webpage card; a dashboard served over HTTPS can only show a
frame that is HTTPS too (browsers block a plain-http page inside an HTTPS one).
