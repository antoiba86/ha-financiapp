---
paths:
  - "home_finance/app/templates/**"
  - "home_finance/app/static/**"
---

# Interface code

- **The URL is the source of truth.** Filters and the selected month are in the URL, so Back and
  bookmarks work. Old URLs keep working.
- Build every URL with `url_for`, so it keeps the ingress prefix.
- **Only CSS picks the layout.** No template or script reads the screen width.
- Jinja escapes all user content. Never use `|safe` on it.
- No inline scripts or styles: the content security policy blocks them.
- Every colour comes from a CSS variable. State shown by colour also has text.
- Do not declare an ARIA role that is not fully implemented.
- Do not use `confirm()` or other browser dialogs. They are unreliable in the phone app.
- **Never leave the user without a sign that the app works.** Read files in the background and show
  the state. Give `data-busy` to a form that can take more than a moment.
