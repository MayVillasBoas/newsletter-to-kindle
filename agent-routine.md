# Daily routine for an AI agent

Paste this into an agent that can run on a schedule, use a browser that is signed in to your email, and run commands. Replace everything in `<angle brackets>`.

---

Every morning, deliver my newsletters to my Kindle.

**Account and address**
- Email: `<my email account>`, in the browser that is already signed in. If it is signed out, tell me and stop.
- Send only to my Send to Kindle address, `<me>@kindle.com`. Never send to anyone else.

**Find the issues**
1. Search all mail, not only the inbox, for issues from the last 48 hours from these senders only: `<sender 1>`, `<sender 2>`, `<sender 3>`.
2. Skip anything that is only an announcement: live events, webinars, replays, "new episode" emails.
3. Check the Sent folder for the last 10 days and skip any issue that was already sent.

**Convert**
1. Get the HTML of the issue from its "View in browser" link. If that page is cut by a paywall, use the HTML of the email body.
2. Run `python build_epub.py --html issue.html --newsletter "<name>" --title "<issue title>" --date <YYYY-MM-DD> --url "<link>" --out <file>.epub --preview preview/`.
3. Look at the first preview page and at the cover. Compare the length of the text with the email: the issue goes complete, never summarized.
4. If something looks wrong, do not send that issue. Tell me what failed.

**Send**
1. One email per issue, with the EPUB attached, an empty body, and the issue title as the subject.
2. If Amazon asks to verify the request, open the verification link of that email once and confirm that the page says it is verified.

**Report**
- Write to me only when something failed. Otherwise, say nothing.

---

**Optional: a weekly digest.** For newsletters that you skim, ask the agent to pick at most five items that pass a test that you write ("I can use this at work this week"), write them in Markdown with a bold title per item, and convert with `--from-markdown digest.md`.
