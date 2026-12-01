# Browser tools

Scan and status need only Python and network access. Preparing applications needs a browser tool that can read fields, upload a local file
and take screenshots. If one is missing, stop before the form and say which.

- **Playwright MCP** (any MCP client): the `@playwright/mcp` package. Install a version you have checked instead of `@latest`, give it its own
  browser profile, and keep only the resume in the folder it may upload from.
- **Claude in Chrome**: it acts in your own browser with your sign-ins, so a separate Chrome profile is safer. Use a new tab and leave others alone.
- **Others**: use the equivalents, and re-read the page after navigation because element references go stale.

Read values back from the page after filling them. Do not use stealth plugins, proxies, CAPTCHA solvers, or anything meant to look human or avoid detection.
