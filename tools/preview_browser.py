from urllib.parse import urldefrag

from playwright.sync_api import Error, sync_playwright

INSPECT = """async () => {
 const images = [...document.images]
 const inspect = [...images]
 const displayed = new Set(images.map(i=>i.src))
 for(const a of document.links) {
   if (!new URL(a.href).pathname.endsWith('.jpg') || displayed.has(a.href)) continue
   displayed.add(a.href)
   const detail = new Image()
   detail.src = a.href
   inspect.push(detail)
 }
 for(let i=0; i<inspect.length; i+=8){
   await Promise.all(inspect.slice(i,i+8).map(img=>{
     img.loading='eager'
     return Promise.race([
       img.decode(),
       new Promise((_, reject)=>setTimeout(()=>reject(Error('Image timeout')),45000))
     ])
   }))
 }
 return {
   overflow: document.documentElement.scrollWidth - innerWidth,
   anchors: [...document.links].map(a=>a.href),
   ids: [...document.querySelectorAll('[id]')].map(el=>el.id),
   count: images.length
 }
}"""


def check(links, counts, local=None):
    """A local check fulfills requests from memory. Hosted checks use signed URLs."""
    names = {url: key for key, url in links.items()}
    errors = []
    with sync_playwright() as runner:
        for engine, device in [
            (runner.webkit, "iPhone 13"),
            (runner.chromium, "Desktop Chrome"),
        ]:
            current = "browser launch"
            try:
                with engine.launch() as browser:
                    context = browser.new_context(
                        **runner.devices[device], service_workers="block"
                    )

                    def route_request(route):
                        key = names.get(urldefrag(route.request.url).url)
                        if key is None:
                            errors.append("Unexpected resource")
                            route.abort()
                        elif local is not None:
                            route.fulfill(
                                body=local(key),
                                content_type="text/html; charset=utf-8"
                                if key in counts
                                else "image/jpeg",
                            )
                        else:
                            route.continue_()

                    context.route("**/*", route_request)
                    page = context.new_page()
                    page.on("pageerror", lambda _: errors.append("Page error"))
                    page.on(
                        "response", lambda r: None if r.ok else errors.append(r.status)
                    )
                    states = {}
                    for current, count in counts.items():
                        response = page.goto(
                            links[current], wait_until="domcontentloaded", timeout=45000
                        )
                        if (
                            not response
                            or not response.ok
                            or not response.headers.get("content-type", "").startswith(
                                "text/html"
                            )
                        ):
                            raise ValueError(f"{current} must render as HTML")
                        state = page.evaluate(INSPECT)
                        if state["overflow"] > 1 or state["count"] != count or errors:
                            raise ValueError(
                                f"{device} layout or loading failure on {current} ({state['overflow']}px overflow, {state['count']} images, {len(errors)} errors)"
                            )
                        states[current] = state
                        menu = page.locator("nav select")
                        if menu.count():
                            target = menu.locator("option").last.get_attribute("value")
                            menu.select_option(target)
                            page.wait_for_function(
                                'id=>location.hash==="#"+id && document.getElementById(id)!==null',
                                arg=target,
                                timeout=5000,
                            )
                        details = page.locator("details:has(img)").first
                        if details.count():
                            details.locator("summary").first.click()
                            details.locator("img").first.wait_for(
                                state="visible", timeout=5000
                            )
                    for current, state in states.items():
                        for link in state["anchors"]:
                            url, fragment = urldefrag(link)
                            key = names.get(url)
                            if (
                                key is None
                                or fragment
                                and fragment not in states.get(key, {}).get("ids", [])
                            ):
                                raise ValueError(f"Broken link on {current}")
                    if errors:
                        raise ValueError(f"Failed requests on {device}")
            except Error:
                raise ValueError(
                    f"{device} failed at {current}. Check browser installation, navigation and image delivery."
                ) from None
