# OSINT Casewatch

Checks GitHub daily for new releases and new OSINT repositories, holds each one for your review,
publishes approved tools to a website, and emails subscribers a description.

## Setup
1. Create a GitHub repository and upload everything in this folder, **including the `.github` folder**. Use the branch `main`.
2. Settings > Pages > Source: **GitHub Actions**.
3. Settings > Actions > General > Workflow permissions: **Read and write**.
4. Issues > Labels: create two labels, `candidate` and `approved`. Make sure Issues are enabled.
5. Create a Buttondown account. Add its API key under Settings > Secrets and variables > Actions as `BUTTONDOWN_API_KEY`.
6. Actions > Casewatch > Run workflow.

## Daily use
Open an issue titled "Review: ...". Check the tool. Edit Price, Category, Live and Description, remove `[edit me]`,
then add the label `approved`. Close the issue to reject it.

## Settings (config.json)
- `signup`: `"closed"` (default) hides the form; you add subscribers in Buttondown. `"open"` shows a public form
  and also needs `buttondown_username`.
- `email_mode`: `"draft"` (default) saves each email in Buttondown for you to send. `"send"` sends automatically.
  Test with draft first.
- `watch_releases`, `search_queries`, `min_stars`: what gets checked.

## Before you share it
- **Closed sign-up only hides the form on this site.** Buttondown may still offer its own public subscribe page.
  Check your Buttondown settings if only approved people should receive email.
- Assume the website, the repository and its review issues can be seen by anyone. Never put case details,
  names of subjects or subscriber lists in them.
- Check current GitHub and Buttondown plans, limits and terms.
- GitHub may pause scheduled workflows in inactive repositories; check the Actions tab if updates stop.
- Only GitHub releases and repository search are checked. Add vendor products by editing `data/tools.json`
  (set `"emailed": false` to include one in the next email).
- Entries copied from the first version keep their original source labels and are not re-checked automatically.
