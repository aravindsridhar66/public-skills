# Form notes

Layouts change; trust the page over these notes. Skip to the next role after 2-3 failed tries.

## Greenhouse
- The scan's `embed/job_app` URL shows the form when a company page hides it.
- Upload the resume with the first "Attach" input; the second is the cover letter.
- Apply as a guest. Do not sign in to MyGreenhouse: its user agreement bars automated use.
- Location and country fields are type-ahead: type, wait, choose, then confirm the value appears.
- Close an open dropdown with Escape before opening another; clicking through one can select the wrong option.
- Type-ahead can match inside words ("Male" matches "Female"; "United States" can pick "Minor Outlying Islands"), so verify the choice.
- An emailed code after Submit is a human check: not submitted. Leave the tab open and log `needs_user`.
- Success: "Thank you for applying" or a /confirmation URL.

## Ashby
- Add `/application` to the job URL. Use the "Resume" input, not "Autofill".
- The "Cover Letter" file input follows Resume and is usually optional. Attach the saved letter there.
- Yes/No answers are buttons in pairs; match each pair to its question. A click can silently miss: check it.
- Success: a green "successfully submitted" box.

## Lever
- Add `/apply`. If hCaptcha shows a challenge, stop and log `needs_user`.

## Gem
- The form is at the bottom of the job page.

## Any form
- Read every Yes/No question in full: some bundle several skills into one answer (see "Bundled questions" in SKILL.md).
- Resume parsing can overwrite fields: upload first, then fill and recheck.
- A required demographic with no saved answer: choose the decline option. If there is none, stop.
- Some submit buttons also accept terms. Show them to the user before asking for approval; arbitration and AI-use terms are stop items.
- Text-message or marketing consent: decline unless `profile.md` says otherwise.
