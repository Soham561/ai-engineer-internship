import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from src.http_client import AsyncHTTPClient
from src.models import ResearchPaper, ResearchPaperContent, Source


ARXIV_NAMESPACE = {
    "atom": "http://www.w3.org/2005/Atom"
}


async def fetch_papers(client, max_results=10, start=0):

    url = (
        "https://export.arxiv.org/api/query"
        "?search_query=cat:cs.AI"
        f"&start={start}"
        f"&max_results={max_results}"
        "&sortBy=submittedDate"
        "&sortOrder=descending"
    )

    xml_text = await client.get_text(url)

    root = ET.fromstring(xml_text)

    papers = []

    for entry in root.findall(
        "atom:entry",
        ARXIV_NAMESPACE
    ):

        title_element = entry.find(
            "atom:title",
            ARXIV_NAMESPACE
        )

        published_element = entry.find(
            "atom:published",
            ARXIV_NAMESPACE
        )

        id_element = entry.find(
            "atom:id",
            ARXIV_NAMESPACE
        )

        if (
            title_element is None
            or published_element is None
            or id_element is None
        ):
            continue

        title = " ".join(
            title_element.text.split()
        )

        paper_url = id_element.text.strip()

        published_date = datetime.fromisoformat(
            published_element.text.replace(
                "Z",
                "+00:00"
            )
        )

        authors = []

        for author in entry.findall(
            "atom:author",
            ARXIV_NAMESPACE
        ):

            name = author.find(
                "atom:name",
                ARXIV_NAMESPACE
            )

            if name is not None:
                authors.append(
                    name.text.strip()
                )

        paper = ResearchPaper(
            source=Source(
                name="arXiv",
                url=paper_url
            ),
            content=ResearchPaperContent(
                title=title,
                authors=authors,
                paper_url=paper_url,
                published_date=published_date
            ),
            collectedAt=datetime.now(timezone.utc)
        )

        papers.append(paper)

    return papers

async def fetch_many_papers(client, total=1000, batch_size=100):

    papers = []
    unique_urls = set()
    start = 0
    empty_batches = 0

    while len(unique_urls) < total:
        batch = await fetch_papers(
            client,
            max_results=batch_size,
            start=start
        )

        if not batch:
            empty_batches += 1
            if empty_batches >= 3:
                print(f"Stopping early: Received {empty_batches} empty batches consecutively.")
                break
        else:
            empty_batches = 0
            for paper in batch:
                url = str(paper.content.paper_url)
                if url not in unique_urls:
                    unique_urls.add(url)
                    papers.append(paper)
                    if len(unique_urls) >= total:
                        break

        print("Fetched:", len(papers))
        start += batch_size

    return papers

def deduplicate_papers(papers):

    unique = {}
    
    for paper in papers:
        url = str(paper.content.paper_url)

        if url not in unique:
            unique[url] = paper

    return list(unique.values())