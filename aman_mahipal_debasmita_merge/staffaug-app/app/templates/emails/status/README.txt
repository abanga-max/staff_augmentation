Candidate status emails, one file per JD stage. They are the defaults: an administrator can change any of them
in the app (Administration > Email Templates) without editing these files, and "Reset to default" goes back here.

Format: the first line is "Subject: ...", then a blank line, then the message (plain text).
Placeholders (Jinja): {{ first_name }}, {{ candidate_name }}, {{ job_title }}, {{ company }}, {{ location }},
{{ stage }}, {{ interview_link }} (interview email only), {{ sender_name }}.
