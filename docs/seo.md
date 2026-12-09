# SEO and metadata

The site is one static page, `web/index.html`, plus the files it links to. Everything is served from the canonical host `https://baud.simontingle.com`.

## What is implemented

- **Head.** `lang="en"`, a title of 60 characters or fewer, a meta description, `robots` set to `index,follow,max-image-preview:large`, a canonical link, `referrer` set to `no-referrer`, `theme-color` and `color-scheme`.
- **Social.** Open Graph and Twitter `summary_large_image` tags, with `og-image.png` (1200x630) and alt text.
- **Landing content.** Server-rendered HTML outside the app, visible with JavaScript off: what it is, how it works, modes, privacy, open source, and an FAQ of 8 questions. There is one `h1`, which is the app title. A `<noscript>` line explains that the app needs JavaScript. `web/nojs.css` removes the boot overlay when scripts are off, so the landing content is not hidden behind it.
- **JSON-LD.** A single `@graph` with a `WebApplication` (free, `UtilitiesApplication`) and a `FAQPage`. The FAQ text is the same as the visible FAQ. `tests_web/test_seo.mjs` checks that they match.
- **Crawlers.** `web/robots.txt` allows everything, including the major AI search and training bots, and names the sitemap. `web/sitemap.xml` lists the one URL.
- **Security contact.** `web/.well-known/security.txt` points to the GitHub security advisory page. It expires one year after it was written; renew it before then.
- **Install and icons.** `web/manifest.webmanifest`, `favicon.svg`, `favicon.ico`, `icon-192.png`, `icon-512.png` and `apple-touch-icon.png`. The icons are the Spectrum colour stripes.
- **Policy.** No inline styles or scripts (JSON-LD data blocks excepted), no cookies, no analytics, and no third-party requests. Only the GitHub link and the schema.org namespace IRI in JSON-LD point elsewhere.

`deploy/build.mjs` copies the new static files and `web/.well-known/`.

## Change the domain

```sh
node deploy/set_domain.mjs baud.example.org
```

The script reads the current host from the canonical link in `web/index.html` and rewrites it in `index.html`, `robots.txt`, `sitemap.xml` and `.well-known/security.txt`. Then check `web/manifest.webmanifest` and `web/index.html` by eye, and update the `Contact` and `Canonical` lines in `security.txt` if they changed. The OG image contains no domain, so it does not need changing.

## Submit to search engines

1. **Google Search Console.** Add the property (a URL-prefix property for `https://baud.simontingle.com/` is the simplest). Verify ownership with the HTML tag or DNS method. Then open **Sitemaps**, submit `sitemap.xml`, and use **URL Inspection** on the home page and **Request indexing**.
2. **Bing Webmaster Tools.** Add the site, verify it (import from Search Console is the quickest), and submit `https://baud.simontingle.com/sitemap.xml`.
3. Optional: IndexNow (Bing, Yandex) can be used to announce changes. It needs a key file at the root, which this site does not have.

Verification tags are not in the page yet. Add them to `<head>` only when the console gives you the code, and keep the page free of third-party scripts.

## Verify

- **Tests.** `node tests_web/test_seo.mjs` builds the site and checks the metadata, JSON-LD, sitemap, robots, security.txt, manifest and assets. `node tests_web/test_web.mjs` runs the browser tests under the strict CSP.
- **Rich Results Test.** Run `https://baud.simontingle.com/` through Google's Rich Results Test. The FAQ and the web app should be recognised.
- **Schema validator.** Paste the page into validator.schema.org to check the JSON-LD.
- **Lighthouse.** In Chrome DevTools, run Lighthouse on the SEO and Accessibility categories (desktop and mobile). Aim for 100 on SEO.
- **Social previews.** Use the Facebook Sharing Debugger and the X Card Validator, or check the link in a chat app, to confirm `og-image.png` shows.
- **Security.** `https://baud.simontingle.com/.well-known/security.txt` should return `text/plain` with a future `Expires` date.
