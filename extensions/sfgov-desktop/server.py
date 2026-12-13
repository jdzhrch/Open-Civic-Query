"""Start OpenCivicQuery's local tools for Claude Desktop, over stdio.

Claude Desktop runs this file with uv from the unpacked extension folder. The server offers
the SF.gov tools, the MuckRock tools, and the two snapshot tools, saves its evidence
snapshots under ~/.opencivicquery/snapshots, and reads SF.gov live from this computer. The
MuckRock tools sign in with the newsroom's own account, which Claude Desktop passes from the
extension's settings as OPENCIVICQUERY_MUCKROCK_USERNAME and OPENCIVICQUERY_MUCKROCK_PASSWORD.
The LegiScan tools are offered only when the user has entered their own LegiScan API key,
which Claude Desktop passes as OPENCIVICQUERY_LEGISCAN_API_KEY, in the form of a LegiScan
key.
"""

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The snapshot tools come along because every answer's rules point to them.
TOOLS = (
    "find_sfgov_news,find_sfgov_meetings,search_sfgov,get_sfgov_page,"
    "search_muckrock_requests,get_muckrock_request,pin_snapshot,get_snapshot"
)
LEGISCAN_TOOLS = "search_congress_bills,get_congress_bill,get_bill_text"


def offered_tools(environ: dict[str, str]) -> str:
    """The tools to offer: the LegiScan ones too when the setting holds a key in LegiScan's
    form, the same check the tools make before they send a key. Claude Desktop passes an empty
    setting as an empty value or as its unfilled ${user_config...} placeholder, and neither
    has that form."""
    from opencivicquery.sources.legiscan import usable_key

    key = environ.get("OPENCIVICQUERY_LEGISCAN_API_KEY", "")
    return f"{TOOLS},{LEGISCAN_TOOLS}" if usable_key(key) else TOOLS


if __name__ == "__main__":
    os.environ.setdefault("OPENCIVICQUERY_CONFIG_PATH", str(HERE / "deployment.yaml"))
    os.environ["OPENCIVICQUERY_TRANSPORT"] = "stdio"
    os.environ["OPENCIVICQUERY_TOOLS"] = offered_tools(dict(os.environ))

    from opencivicquery.mcp_server import main

    main()
