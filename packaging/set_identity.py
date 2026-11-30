"""ממלא את פרטי היוצרת ב-manifest.json וב-README.md (פעם אחת, לפני ה-commit הראשון).

    python packaging/set_identity.py --user my-github-user --name "My Name" --email me@example.com
"""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["manifest.json", "README.md", "LICENSE"]

ap = argparse.ArgumentParser()
ap.add_argument("--user", required=True, help="GitHub username")
ap.add_argument("--name", required=True, help="creator name")
ap.add_argument("--email", required=True, help="contact e-mail")
args = ap.parse_args()

for name in FILES:
    p = ROOT / name
    text = p.read_text(encoding="utf-8")
    new = (text.replace("GITHUB_USERNAME", args.user)
               .replace("CREATOR_NAME", args.name)
               .replace("CONTACT_EMAIL", args.email))
    p.write_text(new, encoding="utf-8")
    print(f"updated {name}" if new != text else f"no placeholders left in {name}")
