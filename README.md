<img src="misc/icon/icon.svg" alt="" width="96" height="96">

# WSU Papers

Opens links to research papers through the Wright State University library, so
a paper shared on a phone opens with library access. Signed in, it also keeps
a list of the papers you open.

A personal project, not an official Wright State University service. Opening
paywalled papers needs your own library sign-in; the library asks for it, and
this app never sees it.

## Open a paper

Go to `/go` and paste a paper's address or its DOI. No account is needed.

| What you paste or share | Where it opens |
|---|---|
| A site anyone can read (arXiv, bioRxiv, medRxiv, PsyArXiv, OSF, PMC, Europe PMC) | As it is |
| A DOI, or a `doi.org` link | The DOI resolver, through the library proxy |
| Any other address | The library proxy, which signs you in when needed |

A link copied from a library proxy page is turned back into the publisher's own
address first, so it is never wrapped twice. The server works all of this out
from the link alone: it does not fetch the paper, and it redirects only to the
library proxy or a listed open-access site.

A link can also open a paper directly:

```
/go?url=https://www.nature.com/articles/...
```

## Share from a phone

The full steps are on the `/go` page.

- **Android:** open `/go` in Chrome and choose Install app or Add to Home
  screen. WSU Papers is then in the Share menu.
- **iPhone and iPad:** add the
  [Open in WSU Papers shortcut](https://www.icloud.com/shortcuts/7657bd2e35454fb1a62e46c60e66d877)
  and paste in the address your server shows on its `/go` page. It is then in
  the Share menu.

<img src="misc/screenshots/iphone-shortcut.png" alt="The shortcut in the iPhone's Shortcuts app: a Text action with the server's address, then Open with the Text and Shortcut Input joined in one entry" width="300">

Paste the address rather than typing it: the iPhone capitalizes the first `x`,
and papers then open without being saved to your list. If you make your own
shortcut, keep the address and Shortcut Input in one entry. Added with the `+`
button, Shortcut Input becomes a second entry, and the iPhone opens two
separate links.

## Your list

While you are signed in, each paper you open is saved to the **Papers** screen.
Only you can see your list. From there you can search it, open a paper again,
copy its library link, or remove it (with ten minutes to undo).

- **Titles** are looked up from the DOI at doi.org. Only the DOI is sent.
- **Send to PRMA** passes a paper to Paper Reference Manager Addons, a separate
  app, to import. The owner sets `papers.prma_url`, and each person saves their
  own PRMA key on the Account screen. There they can also pick one of PRMA's
  scratch lists, and every new paper is then sent to it by itself.

There is no signup: an admin hands out login links or an invite link.

## Run it

It needs Python 3 and nothing else; `scripts/run.sh` sets up its own `.venv`.

```bash
scripts/run.sh       # run the server in the foreground
scripts/login.sh     # print a login link for the owner
scripts/run.sh stop  # stop it
```

On Windows, use `scripts\run.bat` and `scripts\login.bat`.

With Docker:

```bash
docker/run.sh        # build and start the container
docker/login.sh      # print a login link for the owner
docker/logs.sh       # follow the log
docker/update.sh     # pull the latest code and redeploy
```

The first `docker/run.sh` in a new checkout writes `config/config.yaml` and
`config/secret.key`, then stops so you can review the settings.

## Settings

Everything is set in `config/config.yaml`, and most of it on the owner's
Settings screen too. [config/defaults.yaml](config/defaults.yaml) explains
every setting. The ones particular to this app:

| Key | Default | |
|---|---|---|
| `papers.proxy_domain` | `ezproxy.libraries.wright.edu` | the library's EZproxy |
| `papers.direct_hosts` | arXiv, bioRxiv, PMC and others | sites opened without the proxy |
| `papers.lookup_titles` | `true` | look up titles from DOIs |
| `papers.prma_url` | empty | PRMA's address; empty hides Send to PRMA |

Behind a reverse proxy, set `server.public_url` so login links carry the right
address.

`config/secret.key` decrypts the database and is never committed. Back it up
together with the data directory: without it the data cannot be read.

## API and MCP

Make an API key on the Account screen and send it as `Authorization: Bearer
<key>`. To save a paper and get back where it opens:

```bash
curl -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"url": "10.1038/nature12373"}' $URL/api/papers
```

The same operations are MCP tools at `/mcp` (`papers_list`, `papers_save`,
`papers_delete`, `papers_restore`, `papers_send_to_prma`,
`papers_prma_status`, `papers_prma_lists`, `papers_set_prma_list`). The full references are [config/api.md](config/api.md)
and [config/mcp.md](config/mcp.md).

## Development

| Path | |
|---|---|
| `app/papers/` | reading links, looking up titles, sending to PRMA |
| `app/routes/papers.py` | `/go` and the papers API |
| `app/models/papers.py` | the saved list |
| `static/` | the pages, scripts and styles |
| `config/language.yaml` | all the text on the pages |
| `misc/icon/icon.svg` | the app icon |

```bash
.venv/bin/python -m unittest discover -s app/tests -t .  # run the tests
scripts/api_docs.sh                                      # rewrite the API and MCP references
```

The server uses `static/icon.png` for the favicon and the home-screen icons.
After changing the SVG, render it again:

```bash
rsvg-convert -w 512 -h 512 misc/icon/icon.svg -o static/icon.png
```
