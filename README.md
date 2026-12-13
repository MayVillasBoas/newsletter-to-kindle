# newsletter-to-kindle

Turn a newsletter email into a clean book for your Kindle, with a cover you can actually read.

![Cover and first page of an example issue](example/preview.png)

## Why

The newsletters I love die in my inbox. I wanted them on my Kindle, next to my books.

Sending the raw email works, but it looks bad: "view in browser" links, social icons, layout tables, and a cover with letters so small that every issue looks the same in the library. So I fixed that part.

## How it works

`build_epub.py` takes the HTML of one issue and writes one EPUB:

- **One standard cover.** A black band with the newsletter name, the title in large letters, then author, date and reading time. Same layout for every newsletter. The font ships with the project, so the text never falls back to something tiny.
- **No email leftovers.** Headers, footers, unsubscribe links, share buttons, tracking pixels and paywall boxes are removed. The text is not summarized or rewritten.
- **You keep control of the page.** The book does not set a font, size, line spacing or alignment for the body text, so your Kindle settings always win.
- **Made for e-ink.** Upright quotes with a side bar, images sized for the page, captions next to the right image, and a table of contents.

I use it every morning with [The Marginalian](https://www.themarginalian.org), [3-2-1](https://jamesclear.com/3-2-1), [Brain Food](https://fs.blog/newsletter/), [5-Bullet Friday](https://tim.blog) and a few Substack newsletters. Other newsletters should work, but check the first issue.

## Installation

You need Python 3.11 or newer (tested on 3.15).

```bash
git clone https://github.com/MayVillasBoas/newsletter-to-kindle.git
cd newsletter-to-kindle
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Optional tools: [pandoc](https://pandoc.org) for Markdown digests; pango and poppler for `--preview` (`brew install pandoc pango poppler`).

## Usage

Open the issue in your browser ("View in browser"), save the HTML, then:

```bash
.venv/bin/python build_epub.py \
  --html issue.html \
  --newsletter "The Marginalian" \
  --title "How to Bear Your Loneliness" \
  --date 2026-12-09 \
  --url "https://example.com/issue" \
  --out out/issue.epub
```

Try it with the example in this project:

```bash
.venv/bin/python build_epub.py --html example/issue.html \
  --newsletter "The Slow Letter" --author "Ana Example" \
  --title "Reading Is a Place & Other Notes" --date 2026-01-04 \
  --out out/example.epub --preview preview/
```

Then email the EPUB to your [Send to Kindle address](https://www.amazon.com/sendtokindle). Amazon accepts files only from addresses that you approved in your account.

You can also convert your own notes or a digest: `--from-markdown digest.md` instead of `--html`.

## Make it run by itself

I do not run these commands. An AI agent does it every morning at 7: it finds the new issues in my email, converts them, checks the cover, and sends them to my Kindle.

The instructions are in [agent-routine.md](agent-routine.md). They work with any agent that can use a browser, run commands and follow a schedule.

## Customize

- **Newsletters:** add an entry to `newsletters.json` with the name, the author and the prefix to remove from titles. Every issue then gets the same cover.
- **Language of dates and labels:** `--ui-lang pt` or `--ui-lang en`. To make it permanent, create `config.local.json` with `{"ui_lang": "pt"}`.
- **Cover:** sizes and proportions are at the top of `cover.py`.

Run the tests with `.venv/bin/python -m unittest discover tests`.

## Please read the newsletters fairly

This is for issues that you already receive, on your own Kindle. Do not share the books that you make, and do not use it to get around a paywall. If you love a newsletter, pay for it.

Not affiliated with Amazon or with any newsletter named here.

## License

Code: [MIT](LICENSE). The cover font is [Literata](https://github.com/googlefonts/literata), under the [SIL Open Font License](fonts/OFL.txt).
