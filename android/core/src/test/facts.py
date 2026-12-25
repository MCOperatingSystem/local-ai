"""What the computers' country_facts says, to compare the phone's with: arguments as JSON on stdin."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../src"))
from mcos_local_ai import knowledge  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
print(json.dumps([knowledge.country_facts(**a) for a in json.loads(sys.stdin.buffer.read())], ensure_ascii=False))
