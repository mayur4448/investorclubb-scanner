# Investorclubb swing scanner

The website is locked with a username and password. Prices and pages are stored encrypted (`data.enc`).
The workflow in `.github/workflows/site.yml` adds NSE end-of-day prices on weekday evenings and republishes the site.

Secrets needed: `SITE_KEY`, `SITE_USER`, `SITE_PASSWORD`. To change the login, edit the last two and run the workflow again.
