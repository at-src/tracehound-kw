# Outlets without a registry profile

The automatic profile builder refused a profile for these outlets. Each reason is the builder's rule that applied when the profile was built.

| Domain | Reason |
|---|---|
| reuters.com | robots.txt disallows `/` for tracehound |
| wsj.com | robots.txt disallows `/` for tracehound |
| politico.com | robots.txt disallows `/` for tracehound or could not be read |
| marketwatch.com | robots.txt disallows `/` for tracehound |
| barrons.com | robots.txt disallows `/` for tracehound |
| wired.com | robots.txt at `https://wired.com/` could not be read |
| news.sky.com | robots.txt disallows `/` for tracehound |
| economist.com | robots.txt disallows `/` for tracehound |
| nytimes.com | a robots.txt comment reserves AI use |
| bloomberg.com | a robots.txt comment reserves AI use |
| bbc.com | a robots.txt comment reserves AI use |
| dailymail.co.uk | a robots.txt comment reserves AI use |
| aljazeera.com | a robots.txt comment reserves AI use |
| forbes.com | no sitemap, feed or news sitemap allowed by robots.txt was found |
| news.yahoo.com | no sitemap, feed or news sitemap allowed by robots.txt was found |
| arstechnica.com | no sitemap, feed or news sitemap allowed by robots.txt was found |
| usatoday.com | every page and sitemap answers HTTP 402 (payment required) to tracehound's user agent; only robots.txt can be read |

theguardian.com is not in the registry: a comment in its robots.txt states that uses for large language models, machine learning or artificial intelligence are not permitted.
