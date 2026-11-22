---
name: page-to-markdown
description: Turning a web page into clean markdown (headings, lists, tables, links) saved to a file.
---

## When to use
The goal wants a page's content kept, quoted, summarised or compared as text.

## Procedure
1. Open the page with browser_open, then browser_read it in full (scroll with browser_scroll and read
   again until the end of the content; a page that loads more on scroll needs several reads).
2. Keep the content, drop navigation, cookie banners, ads, footers and "related" blocks.
3. Write markdown: the page title as `#`, its headings as `##`/`###`, lists as `-`, tables as pipe
   tables, links as `[text](url)` with absolute URLs, images as `![alt](url)` only when they carry content.
4. Put the source URL and the date read on the first line under the title.
5. Save with file_write (name from the title, lower-case with dashes, `.md`) unless the goal names a file.

## Check
Read the file back: no navigation text, every heading of the page is there, links are absolute.
