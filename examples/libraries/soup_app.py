"""Links and text of a web page, with Beautiful Soup."""

import json
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from hypothesis import strategies as st

from wasm_pyshake import entry

PART = st.sampled_from([
    '<a href="/a?x=1&amp;y=2">one</a>', "<a href='https://example.org/b#c'>two <b>bold</b></a>", "<a>none</a>", "text &lt; é",
    '<p class="x y">open', "</p>", "<br>", "<!-- comment -->", "<ul><li>1<li>2</ul>", "<script>if (a < b) {}</script>",
    '<div id="main">', "</div>", "&copy; &#233; &bad;", "<td>",
])  # fmt: skip


@entry(html=st.lists(PART, max_size=15).map("".join))
def links(html):
    soup = BeautifulSoup(html, "html.parser")
    found = [urljoin("https://example.com/dir/", a["href"]) for a in soup.find_all("a", href=True)]
    return json.dumps({
        "links": found,
        "hosts": sorted({urlsplit(link).netloc for link in found}),
        "bold": [b.get_text() for b in soup.select("a > b, p.x b")],
        "text": soup.get_text(" ", strip=True),
        "html": soup.prettify(),
    })  # fmt: skip
