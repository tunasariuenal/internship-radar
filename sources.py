"""One connector per company. Only public job pages are read, without a login.

Each source has list() -> [job] and describe(job) -> text. A job is a dict with
id, title, url, locations and posted (ISO date or None). Everything raises on
incomplete data, so a half-read site counts as a failure and not as "no jobs".
"""
import html
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

AREA = re.compile(r"munich|m(ü|ue)nchen|neubiberg|feldkirchen|aschheim|garching|germering|freising"
                  r"|unterschlei|ottobrunn|taufkirchen|unterhaching", re.IGNORECASE)


def tls_context():
    """Full certificate checks, but ignoring expired leftovers in the Windows store that break valid sites."""
    context = ssl.create_default_context()
    if sys.platform != "win32":
        return context
    valid = [der for info, der in zip(context.get_ca_certs(), context.get_ca_certs(binary_form=True))
             if ssl.cert_time_to_seconds(info["notAfter"]) > time.time()]
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=b"".join(valid))
    return context


TLS = tls_context()


def parse_json(text):
    try:
        return json.loads(text)
    except ValueError:
        raise ValueError(f"expected data but got: {plain(text)[:80] or 'an empty answer'}") from None


def fetch(url, body=None, parse=str):
    headers = {"User-Agent": "internship-radar/1.0", "Accept": "*/*"}
    if body is not None:
        body, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(request, timeout=40, context=TLS) as response:
                result = parse(response.read().decode("utf-8"))
            time.sleep(0.5)  # be polite to the server
            return result
        except (OSError, ValueError) as error:  # busy sites sometimes send a web page instead of data
            permanent = isinstance(error, urllib.error.HTTPError) and error.code in (400, 401, 403, 404, 410, 422)
            if attempt == 3 or permanent:
                raise
            time.sleep(20 * (attempt + 1))  # long enough for rate limits to pass


def fetch_json(url, body=None):
    return fetch(url, body, parse_json)


def plain(markup):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(markup or ""))).split())


def complete(jobs, found, expected):
    if not expected or found < expected:
        raise RuntimeError(f"incomplete list, got {found} of {expected} jobs")
    return jobs


def job_posting(url, page=None):
    """The schema.org JobPosting that many career pages embed for search engines."""
    for block in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", page or fetch(url), re.S):
        data = json.loads(block, strict=False)
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return data
    raise RuntimeError(f"no job data on {url}")


def posting_text(posting):
    fields = ("description", "responsibilities", "qualifications", "skills", "experienceRequirements")
    return plain(" ".join(posting[f] for f in fields if isinstance(posting.get(f), str)))


class Source:
    def describe(self, job):
        return posting_text(job_posting(job["url"]))


class Eightfold(Source):
    def __init__(self, host, domain):
        self.host, self.domain = host, domain

    def get(self, path, **params):
        query = urllib.parse.urlencode({"domain": self.domain, **params})
        return fetch_json(f"https://{self.host}/api/pcsx/{path}?{query}")["data"]

    def list(self):
        jobs, total = {}, None
        for _ in range(4):  # results can move between pages while reading, so missed jobs get another pass
            start = 0
            while total is None or start < total:
                data = self.get("search", query="", location="Munich", start=start, sort_by="timestamp")
                total = data["count"]
                if not data["positions"]:
                    break
                for raw in data["positions"]:
                    jobs[raw["id"]] = {
                        "id": str(raw["id"]), "title": raw["name"], "locations": raw["locations"],
                        "url": f"https://{self.host}{raw['positionUrl']}",
                        "posted": datetime.fromtimestamp(raw["postedTs"], timezone.utc).date().isoformat()}
                start += len(data["positions"])
            if len(jobs) >= total:
                break
        return complete(list(jobs.values()), len(jobs), total)

    def describe(self, job):
        return plain(self.get("position_details", position_id=job["id"], hl="en")["jobDescription"])


class Workday(Source):
    def __init__(self, host, tenant, site):
        self.api, self.site = f"https://{host}/wday/cxs/{tenant}/{site}", f"https://{host}/{site}"

    def list(self):
        jobs, found, total = {}, 0, None
        while total is None or found < total:
            data = fetch_json(self.api + "/jobs", {"appliedFacets": {}, "limit": 20, "offset": found,
                                                   "searchText": "Munich"})
            total = data["total"] if total is None else total  # later pages report 0
            if not data["jobPostings"]:
                break
            found += len(data["jobPostings"])
            for raw in data["jobPostings"]:
                where, path = raw.get("locationsText", ""), raw.get("externalPath")
                if path and (AREA.search(where + path) or re.match(r"\d+ Locations", where)):
                    jobs[path] = {"id": path.rsplit("_", 1)[-1], "title": raw["title"], "locations": [where],
                                  "url": self.site + path, **self.posted(raw.get("postedOn", ""))}
        return complete(list(jobs.values()), found, total)

    @staticmethod
    def posted(text):
        days = re.search(r"(\d+)(\+?) Day", text)
        age = int(days.group(1)) if days else 1 if "Yesterday" in text else 0
        return {"posted": (date.today() - timedelta(days=age)).isoformat(), "older": bool(days and days.group(2))}

    def describe(self, job):
        info = fetch_json(self.api + job["url"].removeprefix(self.site))["jobPostingInfo"]
        job["locations"] = [info["location"], *info.get("additionalLocations", [])]
        if info.get("startDate"):
            job.update(posted=info["startDate"], older=False)
        return plain(info["jobDescription"])


class Apple(Source):
    SITE = "https://jobs.apple.com/en-us"

    @staticmethod
    def data(url, key):
        found = re.search(r'__staticRouterHydrationData = JSON\.parse\((".*?")\);', fetch(url), re.S)
        stack = [json.loads(json.loads(found.group(1)))["loaderData"]]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                if key in item:
                    return item
                stack.extend(item.values())
        raise RuntimeError(f"no {key} on {url}")

    def list(self):
        jobs, found, page = {}, 0, 1
        while True:
            data = self.data(f"{self.SITE}/search?location=munich-MUN&page={page}", "searchResults")
            for raw in data["searchResults"]:
                number = raw["id"].removeprefix("PIPE-")
                jobs[number] = {
                    "id": number, "title": raw["postingTitle"], "posted": raw["postDateInGMT"][:10],
                    "locations": [place["name"] for place in raw["locations"]],
                    "url": f"{self.SITE}/details/{number}/{raw['transformedPostingTitle']}"}
            found, page = found + len(data["searchResults"]), page + 1
            if not data["searchResults"] or found >= data["totalRecords"]:
                return complete(list(jobs.values()), found, data["totalRecords"])

    def describe(self, job):
        raw = self.data(job["url"], "jobsData")["jobsData"]
        fields = ("description", "responsibilities", "minimumQualifications", "preferredQualifications")
        return plain(" ".join(raw.get(f) or "" for f in fields))


class Oracle(Source):
    """Texas Instruments. Its Munich-area site is Freising."""
    API = "https://edbz.fa.us2.oraclecloud.com/hcmRestApi/resources/latest"

    def list(self):
        jobs, found = [], 0
        while True:
            data = fetch_json(
                f"{self.API}/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations"
                f"&finder=findReqs;siteNumber=CX,limit=25,offset={found},keyword=Freising,"
                "sortBy=POSTING_DATES_DESC")["items"][0]
            for raw in data["requisitionList"]:
                places = [raw["PrimaryLocation"], *(p["Name"] for p in raw.get("secondaryLocations", []))]
                if any(AREA.search(p) or p == "Germany" for p in places):
                    jobs.append({"id": str(raw["Id"]), "title": raw["Title"], "locations": places,
                                 "url": f"https://careers.ti.com/en/sites/CX/job/{raw['Id']}",
                                 "posted": raw["PostedDate"][:10]})
            found += len(data["requisitionList"])
            if not data["requisitionList"] or found >= data["TotalJobsCount"]:
                return complete(jobs, found, data["TotalJobsCount"])

    def describe(self, job):
        raw = fetch_json(f"{self.API}/recruitingCEJobRequisitionDetails?onlyData=true"
                         f"&finder=ById;Id=%22{job['id']}%22,siteNumber=CX")["items"][0]
        fields = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")
        return plain(" ".join(raw.get(f) or "" for f in fields))


class FromLinks(Source):
    """Sites where the list only gives links, so each job page is read for its details."""

    def links(self):
        raise NotImplementedError

    def list(self):
        jobs = []
        for number, url in sorted(self.links().items()):
            posting = job_posting(url)
            self.cache[number] = posting_text(posting)
            jobs.append({"id": number, "title": html.unescape(posting["title"]), "url": url, "locations": ["Munich"],
                         "posted": (posting.get("datePosted") or "")[:10] or None})
        return jobs

    def __init__(self):
        self.cache = {}

    def describe(self, job):
        return self.cache[job["id"]]


class Renesas(FromLinks):
    def links(self):
        urls = re.findall(r"<loc>([^<]+/job/[^<]+)</loc>", fetch("https://jobs.renesas.com/vacanciessitemap.xml"))
        if not urls:
            raise RuntimeError("empty job sitemap")
        return {u.rsplit("-", 1)[-1]: u for u in urls if AREA.search(u.rsplit("-in-", 1)[-1])}


class Synopsys(FromLinks):
    def links(self):
        return self.parse(fetch("https://careers.synopsys.com/location/munich-jobs/44408/2921044-2951839-2867714/4"))

    @staticmethod
    def parse(page):
        total = int(re.search(r'data-total-job-results="(\d+)"', page).group(1))
        # The link names only a job's first city, so a Munich job can be under /job/dublin/. Everything in the
        # result list is in Munich; the links after the list are adverts for jobs elsewhere.
        results = re.search(r'<section id="search-results-list".*?</section>', page, re.S)
        if not results:
            raise RuntimeError("the job list layout has changed")
        paths = set(re.findall(r'href="(/job/[^"]+/\d+)"', results.group(0)))
        if len(paths) < total:
            raise RuntimeError(f"incomplete list, got {len(paths)} of {total} jobs")
        return {p.rsplit("/", 1)[-1]: "https://careers.synopsys.com" + p for p in paths}


class RohdeSchwarz(Source):
    SITE = "https://www.rohde-schwarz.com"
    PAGE = 30

    def list(self):
        jobs, offset = {}, 0
        while True:
            query = urllib.parse.urlencode({"term": "*", "filter[rsCity][]": "Munich", "offset": offset})
            page = fetch(f"{self.SITE}/us/career/jobs/career-jobboard_251573.html?{query}")
            rows = len(set(re.findall(r'id="jobboard-search-table-heading-(\d+)', page)))
            hits = re.findall(r'href="(/us/career/jobs/[^"]+_251563-(\d+)\.html)"\s+'
                              r'class="accordion-table-list-item-title-link">(.*?)</a>', page, re.S)
            if bool(rows) != bool(hits):
                raise RuntimeError("the job board layout has changed")
            for path, number, title in hits:
                jobs[number] = {"id": number, "title": plain(title), "url": self.SITE + path,
                                "locations": ["Munich"], "posted": None}
            offset += self.PAGE
            if rows < self.PAGE:
                return complete(list(jobs.values()), len(jobs), max(len(jobs), 1))

    def describe(self, job):
        page = fetch(job["url"])
        posting = job_posting(job["url"], page)
        job["posted"] = (posting.get("datePosted") or "")[:10] or None
        # The embedded data lacks the qualifications, so the visible text is read as well.
        text = plain(re.sub(r"<(script|style|header|footer|nav)\b.*?</\1>", " ", page, flags=re.S))
        ad = re.search(r"Ref\. Number(.*?)(Contact and further information|Kontakt und weitere Informationen|$)", text)
        if not ad:
            raise RuntimeError(f"the layout of {job['url']} has changed")
        return posting_text(posting) + " " + ad.group(1)


SOURCES = {
    "Infineon": Eightfold("jobs.infineon.com", "infineon.com"),
    "Apple": Apple(),
    "NXP": Workday("nxp.myworkdayjobs.com", "nxp", "careers"),
    "Intel": Workday("intel.wd1.myworkdayjobs.com", "intel", "External"),
    "Renesas": Renesas(),
    "Rohde & Schwarz": RohdeSchwarz(),
    "Synopsys": Synopsys(),
    "Cadence": Workday("cadence.wd1.myworkdayjobs.com", "cadence", "External_Careers"),
    "Texas Instruments": Oracle(),
    "Qualcomm": Eightfold("careers.qualcomm.com", "qualcomm.com"),
}
