# Changelog

> 🇭🇺 **Magyarul a lap alján — [ugorj a magyar változatra](#magyar).**

## 2.2.5 — 2027-01-01

**Changed — fewer steps on the sign-in page**

The copy-paste step itself has to stay: the identity server offers no other sign-in to an add-on (only a redirect to `localhost`, and no sign-in by a code entered on another device).

- Pasting the redirect URL sends it – no **Submit** click. It can be pasted anywhere on the page, and on a computer the box is ready for Ctrl+V when you come back from the Kifli tab.
- **Start login** (shown after a log-out or a failed attempt) opens the Kifli sign-in page at once, instead of first showing a second button. If the browser blocks the new tab, the page shows the link as before.
- The page follows the sign-in by itself: it shows when the sign-in finished, failed or is needed again, without reloading it by hand. Unsaved changes of the tool checkboxes are kept.

Without JavaScript the page works as before.

**Updated — dependencies**

- `mcp-proxy` 0.15.0 → 0.15.4 (serves the SSE endpoint): when the add-on stops or restarts, the proxy now closes the process behind it cleanly.
- `mcp` stays on 1.30.0, the latest 1.x: `mcp-proxy` does not support `mcp` 2.x yet.

## 2.2.4 — 2026-11-23

**Fixed — a new sign-in needed while the add-on runs could not be completed on the page**

When the identity server rejects the saved sign-in while the add-on runs (it no longer renews the token), the add-on asks for a new sign-in. The sign-in itself worked, but the page did not notice: it kept showing "exchanging token…" with the old sign-in link, every further paste answered "No login in progress", and the start button did not come back until the add-on was restarted. Meanwhile every tool request from Home Assistant waited for the sign-in instead of getting an answer.

- After the pasted URL the page now shows the result (signed in, or the error), and Home Assistant's MCP integration is reloaded as after any sign-in.
- Until the new sign-in, Home Assistant gets an empty tool list at once (as before the first sign-in), instead of waiting.
- A URL from an earlier sign-in attempt (e.g. a link from an older log line) is refused with a message, and the sign-in in progress goes on.
- If the token exchange fails, the page shows the error at once and offers a new sign-in.

If your page is stuck like this: restart the add-on. If you already pasted the URL, the sign-in was saved and no new one is needed.

**Fixed — Assist no longer stops when the Kifli MCP cannot be reached**

Home Assistant's MCP integration gives the tool list 30 seconds. When it did not arrive in time (e.g. while a new sign-in was needed) or failed, the integration did not load, its LLM API disappeared, and every Assist conversation using it failed – not just the Kifli tools.

- The add-on now always answers in time. While the Kifli MCP cannot be reached, Home Assistant gets the last tool list the add-on saw (kept in `/data`, so also after a restart), and a tool call answers that Kifli is unavailable right now (sign-in needed, or reconnecting) – the assistant can tell you so.
- A tool call that Kifli does not answer in 25 seconds gets such an answer too, instead of Home Assistant's timeout; the request is not cancelled halfway (it may still be carried out, so check e.g. the cart before repeating it).
- **New:** when a new sign-in is needed, a Home Assistant notification (*Kifli MCP – be kell jelentkezni*) says so; it is dismissed after the sign-in.

## 2.2.3 — 2026-11-20

**Updated — dependencies**

- `mcp-proxy` 0.14.0 → 0.15.0 (serves the SSE endpoint). Tool results that carry only structured data now also come with a readable JSON text, and the endpoint log lines are clearer. 0.15.0 can also require a Bearer token on its port (`MCP_PROXY_AUTH_TOKEN`); the add-on does not use it, because the Home Assistant MCP integration cannot send one, so the SSE port still has no authentication of its own.
- `python-multipart` ≥ 0.0.34.

No configuration change and no new sign-in needed.

## 2.2.2 — 2026-11-08

**Fixed — no new sign-in when the token expires while the add-on runs**

If the add-on started with a still valid sign-in (e.g. a restart soon after the previous one), the token could not be renewed once it expired while the add-on was running: the add-on logged a new sign-in link, and Assist could not use the Kifli tools until the add-on was restarted. Since 2.1.2 the identity server's details were restored at start only if the token had already expired; without them the MCP SDK tried to renew the token at the wrong address, then asked for a sign-in. They are now restored (or looked up) right before the token is renewed. If the identity server cannot be reached at that moment (e.g. a network outage), the token is not sent anywhere else and no new sign-in is requested: the saved sign-in is kept and renewing is retried later, also at add-on start. If you are affected: restart the add-on, no new sign-in is needed.

## 2.2.1 — 2026-11-06

**Security — fixes from a security review**

- **Log out now ends the access.** It used to delete only the saved token: the token stayed in memory and the connection to the Kifli MCP stayed open, so the tools kept working although the page said you were logged out. Now the token is forgotten in memory too, the connection is closed (the server is told), a sign-in in progress is abandoned, and tool calls are refused until you sign in again.
- **The sign-in page only answers Home Assistant ingress.** Its port is not published to the host, but other add-ons on the internal network could open it directly, without Home Assistant's login, and e.g. log you out. It now accepts requests from the Supervisor's address (`172.30.32.2`) only, and no longer trusts forwarded headers, which anyone can set.
- **The sign-in belongs to one MCP endpoint.** After changing `country` or `mcp_url` the saved token was first sent to the new address. The endpoint is now saved with the token; a different one needs a new sign-in. `mcp_url` must be an `https://` address (the add-on stops with an error otherwise). Tokens saved by earlier versions are taken to belong to the endpoint in use at the first start after the update, so an endpoint change made together with the update cannot be detected.

Not changed: the SSE port (42783) still has no authentication of its own (see *Networking & security* in the documentation).

## 2.2.0 — 2026-11-06

**Updated — mcp-proxy 0.14.0**

The SSE endpoint is served by `mcp-proxy`, now updated from 0.11.0 to 0.14.0 (security fixes in its dependencies, more reliable sessions). Since 0.13.3 it only answers requests addressed to a host name it knows, as protection against DNS rebinding; any other gets `421 Misdirected Request`. Without the changes below, the update would have cut Home Assistant off from the add-on.

- The add-on now asks the Supervisor for the host's IP addresses and host name and for its own internal host name and IP address, and accepts all of these on any port, so `http://<ha-ip>:42783/sse` and `http://<add-on hostname>:42783/sse` keep working, also with a remapped host port. For the IP addresses the add-on now uses the Supervisor API (`hassio_api`, default role).
- **New option: `allowed_hosts`** — if Home Assistant reaches the add-on by another name (a DNS name, a reverse proxy), add it here.
- The accepted host names are printed in the add-on log at start.

The `mcp` 2.x update stays on hold: `mcp-proxy` does not support it yet.

## 2.1.2 — 2026-10-23

**Fixed — you no longer have to sign in again after every restart**

After an add-on restart (an update, a Home Assistant reboot) the sign-in was often lost and the Kifli MCP page asked you to sign in again. The MCP SDK loads the saved token on start but not when it expires, so it sent an already expired access token; the server answered 401, and on a 401 the SDK starts a new sign-in instead of using the refresh token it had.

- The token's expiry and the identity server's details are now saved next to the token, so after a restart an expired token is renewed with the refresh token, without a new sign-in.
- Tokens saved by earlier versions (without an expiry) are renewed once on the first start; the identity server's details are looked up the same way the SDK does.
- If renewing is not possible (e.g. the refresh token itself expired), you are asked to sign in, as before.

## 2.1.1 — 2026-10-23

**Security — MCP Python SDK updated to 1.30.0**

The add-on ran on `mcp` 1.26.0, which has open security advisories (three of them high): [GHSA-jpw9-pfvf-9f58](https://github.com/advisories/GHSA-jpw9-pfvf-9f58), [GHSA-vj7q-gjh5-988w](https://github.com/advisories/GHSA-vj7q-gjh5-988w), [GHSA-hvrp-rf83-w775](https://github.com/advisories/GHSA-hvrp-rf83-w775) and [GHSA-84m7-p3x7-pcfv](https://github.com/advisories/GHSA-84m7-p3x7-pcfv). The Python dependencies are now pinned in one place (`requirements.txt`), shared by the add-on and the tests, so security updates reach the add-on itself.

**Fixed — tool-list notifications are no longer lost**

If Home Assistant could not be reached when a tool appeared or disappeared upstream, the notification and the `kifli_mcp_new_tool` / `kifli_mcp_removed_tool` events were lost. They are now kept and retried at the next tool listing, and the notification and the events are retried separately, so only what failed is sent again. Each report is now a separate notification, so a later one no longer overwrites an earlier, unread one.

**Fixed — the schema shim no longer loosens tool parameter limits**

The shim rewrites the upstream tool schemas into a form Home Assistant and the LLM APIs accept. In a few cases the rewritten schema allowed values the original did not:

- **`allOf`:** only the first part was kept, so the limits in the other parts were lost (e.g. a quantity that had to be at least 1 could be 0). Now every part counts: the tighter lower and upper bounds, all required fields and all properties are kept, and enums are intersected.
- **Draft-04 strict bounds** (`"minimum": 0, "exclusiveMinimum": true`): the strictness was dropped, so 0 was allowed. For integers the bound now becomes the next whole number (`minimum: 1`). For decimal numbers the bound stays inclusive, because the strict form is exactly what Home Assistant's converter breaks (see 1.2.1).
- **Strict bounds that are not whole numbers on integers** were rounded the wrong way (`exclusiveMaximum: 9.5` became `maximum: 8` instead of 9).

Only tool schemas that use these forms are affected; everything else is converted exactly as before. Found by CodeRabbit in the review of [#4](https://github.com/v1k70rk4/ha-kifli-mcp/pull/4).

## 2.1.0 — 2026-10-23

**New — turn individual Kifli tools on or off**

So a voice assistant can, for example, search, fill the cart and read orders, but cannot pay, book a timeslot or cancel an order.

- **Tools card** on the **Kifli MCP** sidebar page, with a checkbox per upstream tool. Unchecked tools are left out of the tool list Home Assistant sees **and refused when called**, so they cannot be used even by a client that connects to the SSE port directly.
- Saving reloads the Home Assistant MCP integration, so the change is live within seconds. If that reload fails, the page says so instead of reporting success.
- **Nothing disappears on update:** on the first start every tool currently offered is enabled.
- **New or removed upstream tools are reported once:** a persistent notification, plus the `kifli_mcp_new_tool` / `kifli_mcp_removed_tool` events for automations. New tools start **disabled** unless the new `new_tools_enabled` option is on.
- A tool that disappears upstream for a while keeps its on/off setting when it comes back.
- If the settings file (`/data/tool_settings.json`) is ever corrupted, every tool is treated as new instead of all being switched on: with the default `new_tools_enabled: false` they come in disabled, with a notification. The broken file is kept as `tool_settings.corrupt`.
- Tool descriptions on the page are shown in Hungarian when `country` is `hu` (the model still gets the upstream text).
- Docs: the SSE port has no authentication of its own – the *Networking & security* section explains how to keep it internal.

Thanks to [@wenandras](https://github.com/wenandras) for the feature and for testing it on a Home Assistant Green with a live account ([#3](https://github.com/v1k70rk4/ha-kifli-mcp/pull/3)).

## 2.0.1 — 2026-10-22

**Fixed — the add-on did not build on aarch64 (e.g. Home Assistant Green)**

The Dockerfile defaulted `BUILD_FROM` to the `amd64` base image. The add-on has no `build.yaml` (the current Supervisor flags it as deprecated), so the Supervisor only passes `BUILD_ARCH`, and on ARM the build stopped with:

```
ERROR: failed to solve: ghcr.io/home-assistant/amd64-base:latest: ... no match for platform in manifest: not found
```

- The base image is now derived from `BUILD_ARCH` (`ghcr.io/home-assistant/${BUILD_ARCH}-base:latest`), so `amd64` and `aarch64` each build on their own base image.
- No change on `amd64`.

Thanks to [@wenandras](https://github.com/wenandras) for the fix and for testing it on a Home Assistant Green ([#1](https://github.com/v1k70rk4/ha-kifli-mcp/pull/1)).

## 2.0.0 — 2026-10-16

**Breaking — sign-in is now OAuth; the `email` / `password` options are gone**

In October 2026 the Rohlik Group switched off the `rhl-email` / `rhl-pass` header login on its MCP servers. The endpoint now answers every request with:

```
401 RHL-EMAIL/RHL-PASS header login is obsolete and no longer supported. Authenticate with OAuth instead.
```

With 1.x this showed up in Home Assistant as `Timeout when listing tools` on the MCP integration and `Error getting LLM API … not found` in Assist, because the bundled `mcp-remote` sat waiting for a browser that never came.

- **OAuth 2.1 (PKCE) sign-in** using the MCP Python SDK's built-in client: discovery, dynamic client registration, token exchange and **automatic refresh** (`offline_access` is requested explicitly). Tokens live in `/data/oauth/`.
- **New "Kifli MCP" sidebar page (ingress)** to sign in. The identity server only allows a `localhost` redirect, so after logging in you paste the `http://localhost:3334/oauth/callback?code=…` URL your browser lands on into the page – it is a two-step, one-time process.
- After a successful sign-in the add-on **reloads the Home Assistant MCP integration** itself (`homeassistant_api`), so the tools appear within seconds instead of at the next 30-minute poll.
- While not signed in the shim returns an **empty tool list** instead of hanging, so Assist keeps working and the integration no longer sits in `setup_retry`.
- **Removed:** Node.js and `mcp-remote` (smaller image), `host_network` (the SSE port is mapped instead), the `email` / `password` options (kept in the schema as optional no-ops so existing configurations still validate – delete them).

Update, start the add-on, open **Kifli MCP** in the sidebar, sign in once.

## 1.2.1 — 2026-09-09

**Fixed — every MCP tool disappeared on Home Assistant 2026.9+**

Home Assistant 2026.9 replaced its schema converter (`voluptuous-openapi` → `probatio`). The new converter rewrites the draft 2020-12 *numeric* `exclusiveMinimum` / `exclusiveMaximum` into the obsolete draft-04 *boolean* form:

```
sent by the shim:        {"exclusiveMinimum": 0, "type": "integer"}
after HA converts it:    {"minimum": 0, "exclusiveMinimum": true, "type": "number"}
```

Draft 2020-12 requires a *number* there, so `true` is invalid. The Anthropic API rejects the **entire tool list** over one bad schema, which is why *all* tools vanished at once with:

```
tools.NN.custom.input_schema: JSON schema is invalid.
```

Three upstream tools carried numeric exclusive bounds: `add_products_to_shopping_list`, `remove_products_from_shopping_list`, `delete_shopping_list`.

- The shim now normalizes exclusive bounds before emitting them: `integer` types get the exact inclusive equivalent (`exclusiveMinimum: 0` → `minimum: 1`), other types keep the bound and drop the keyword.
- Verified against all 61 live tools through the real `probatio` round-trip: 3 schemas invalid before, 0 after, the other 58 unchanged.
- Internal: cleaned up all Ruff findings in the shim (no behaviour change).

The upstream schemas were valid throughout — this is a workaround for a converter regression, not a bug in the Rohlik Group MCP.

## 1.2.0 — 2026-06-25

- **Multi-country support.** New `country` option for the Rohlik Group endpoints: `hu` (Kifli.hu), `cz` (Rohlik.cz), `at` (Gurkerl.at), `de` (Knuspr.de), `ro` (Sezamo.ro).
- New optional `mcp_url` option to override the country-based endpoint.
- Renamed to *Rohlik Group (hu, cz, at, de, ro) MCP Connector*; bilingual documentation.
- Upgrading from a version without `country` defaults to `hu`, so existing setups keep working unchanged.

## 1.1.5 — 2026-01-25

- First public release: Rohlik Group MCP → SSE bridge for the Home Assistant MCP client.
- Built-in schema shim: inlines local `$ref`s, flattens unions, strips unsupported keywords, and fixes empty object `properties`.
- Add-on linting: dropped the default `boot` key and the deprecated `armv7` / `armhf` architectures.

---

<a name="magyar"></a>

# 🇭🇺 Változásnapló

## 2.2.5 — 2027-01-01

**Változott — kevesebb lépés a bejelentkező oldalon**

A másolás-beillesztés maga megmarad: az identity-szerver egy add-onnak nem kínál más bejelentkezést (csak `localhost`-ra irányít át, és nincs másik eszközön beírható kódos belépés).

- A beillesztett átirányítási címet az oldal magától beküldi – nem kell a **Beküldés** gomb. Az oldalon bárhová beilleszthető, számítógépen pedig a mező már Ctrl+V-re kész, amikor visszajössz a Kifli füléről.
- A **Bejelentkezés indítása** gomb (kijelentkezés vagy sikertelen próbálkozás után látszik) rögtön megnyitja a Kifli belépőoldalát, nem előbb egy második gombot mutat. Ha a böngésző letiltja az új fület, az oldal a linket mutatja, mint eddig.
- Az oldal magától követi a bejelentkezést: megmutatja, ha sikerült, hibára futott vagy újra kell, kézi frissítés nélkül. A funkciók pipáinak el nem mentett módosítása megmarad.

JavaScript nélkül az oldal úgy működik, mint eddig.

**Frissítve — függőségek**

- `mcp-proxy` 0.15.0 → 0.15.4 (ez szolgálja ki az SSE végpontot): az add-on leállításakor vagy újraindításakor a proxy most rendesen lezárja a mögötte futó folyamatot.
- Az `mcp` marad 1.30.0, a legutolsó 1.x: az `mcp-proxy` még nem támogatja az `mcp` 2.x-et.

## 2.2.4 — 2026-11-23

**Javítva — a futás közben szükséges új bejelentkezést nem lehetett befejezni az oldalon**

Ha az identity szerver futás közben elutasítja a mentett bejelentkezést (nem újítja meg a tokent), az add-on új bejelentkezést kér. Maga a bejelentkezés sikerült, de az oldal ezt nem vette észre: továbbra is „token csere…” állapotot és a régi bejelentkező linket mutatta, minden újabb beillesztésre azt írta, hogy „Most nincs folyamatban bejelentkezés”, és az indító gomb az add-on újraindításáig nem jött vissza. Közben a Home Assistant minden eszközkérése a bejelentkezésre várt, ahelyett hogy választ kapott volna.

- A beillesztett cím után az oldal most az eredményt mutatja (bejelentkezve, vagy a hibát), és a Home Assistant MCP-integrációja újratöltődik, mint bármely bejelentkezés után.
- Az új bejelentkezésig a Home Assistant azonnal üres eszközlistát kap (mint az első bejelentkezés előtt), nem vár.
- Egy korábbi bejelentkezési kísérlet címét (pl. egy régebbi naplósor linkjéből) üzenettel elutasítja, és a folyamatban lévő bejelentkezés megy tovább.
- Ha a token csere nem sikerül, az oldal azonnal mutatja a hibát, és új bejelentkezést kínál.

Ha nálad így beragadt az oldal: indítsd újra az add-ont. Ha a címet már beillesztetted, a bejelentkezés elmentődött, újra nem kell bejelentkezni.

**Javítva — nem áll le az Assist, ha a Kifli MCP nem érhető el**

A Home Assistant MCP-integrációja 30 másodpercet ad a funkciólistára. Ha ez nem jött meg időben (pl. amíg új bejelentkezés kellett), vagy hibát adott, az integráció nem töltődött be, eltűnt az LLM API-ja, és minden Assist beszélgetés hibára futott, amely használta – nem csak a Kifli funkciók.

- Az add-on most mindig időben válaszol. Amíg a Kifli MCP nem érhető el, a Home Assistant a legutóbb látott funkciólistát kapja (a `/data`-ban tárolva, így újraindítás után is), egy funkció hívására pedig azt a választ, hogy a Kifli jelenleg nem érhető el (be kell jelentkezni, vagy a kapcsolat épül újra) – ezt az asszisztens el tudja mondani.
- Ha a Kifli 25 másodpercen belül nem válaszol egy hívásra, szintén ilyen választ kap a Home Assistant, nem időtúllépést; a kérést nem szakítja félbe (még végrehajtódhat, ezért ismétlés előtt nézd meg pl. a kosarat).
- **Új:** ha új bejelentkezés kell, a Home Assistantban értesítés jelenik meg (*Kifli MCP – be kell jelentkezni*); bejelentkezés után eltűnik.

## 2.2.3 — 2026-11-20

**Frissítve — függőségek**

- `mcp-proxy` 0.14.0 → 0.15.0 (ez szolgálja ki az SSE végpontot). A csak strukturált adatot visszaadó eszközök válasza most olvasható JSON szöveget is tartalmaz, és a végpontok naplósorai érthetőbbek. A 0.15.0 Bearer tokent is meg tud követelni a portján (`MCP_PROXY_AUTH_TOKEN`); az add-on ezt nem használja, mert a Home Assistant MCP integrációja nem tud ilyet küldeni, így az SSE portnak továbbra sincs saját hitelesítése.
- `python-multipart` ≥ 0.0.34.

Beállítást módosítani és újra bejelentkezni nem kell.

## 2.2.2 — 2026-11-08

**Javítva — nem kér új bejelentkezést, ha a token futás közben jár le**

Ha az add-on még érvényes bejelentkezéssel indult (pl. egy korábbi után nem sokkal újraindítva), a tokent nem tudta megújítani, amikor az futás közben lejárt: a naplóba új bejelentkező linket írt, és az Assist az add-on újraindításáig nem érte el a Kifli funkciókat. A 2.1.2 óta az identity szerver adatait induláskor csak akkor töltötte vissza, ha a token már lejárt; ezek nélkül az MCP SDK rossz címen próbálta megújítani a tokent, majd bejelentkezést kért. Most közvetlenül a token megújítása előtt tölti vissza (vagy kéri le). Ha az identity szerver épp nem érhető el (pl. hálózati kimaradás), a tokent nem küldi máshová, és nem kér új bejelentkezést: a mentett bejelentkezés megmarad, és a megújítást később újra megpróbálja, induláskor is. Ha érint: indítsd újra az add-ont, új bejelentkezés nem kell.

## 2.2.1 — 2026-11-06

**Biztonság — javítások egy biztonsági átvizsgálás alapján**

- **A kijelentkezés most megszünteti a hozzáférést.** Eddig csak a mentett tokent törölte: a token a memóriában maradt, és a Kifli MCP felé nyitott kapcsolat is élt, így az eszközök tovább működtek, pedig az oldal kijelentkezett állapotot mutatott. Most a token a memóriából is törlődik, a kapcsolat lezárul (a szerver is értesül), a folyamatban lévő bejelentkezés megszakad, és újabb bejelentkezésig az eszközhívásokat elutasítja.
- **A bejelentkező oldal csak a Home Assistant ingressnek válaszol.** A portja nincs a hostra kivezetve, de a belső hálózaton futó más add-onok közvetlenül, a Home Assistant bejelentkezése nélkül is megnyithatták, és például kijelentkeztethettek. Most csak a Supervisor címéről (`172.30.32.2`) fogad kérést, és nem bízik a továbbított fejlécekben, amelyeket bárki beállíthat.
- **A bejelentkezés egy MCP végponthoz tartozik.** A `country` vagy az `mcp_url` megváltoztatása után a mentett token először az új címre ment. Most a token mellé a végpont is elmentődik; más végponthoz új bejelentkezés kell. Az `mcp_url` csak `https://` cím lehet (különben az add-on hibával leáll). A korábbi verziók által mentett tokeneket a frissítés utáni első induláskor a használt végponthoz kötjük, így a frissítéssel egy időben végzett végpontváltást nem lehet észrevenni.

Nem változott: az SSE portnak (42783) továbbra sincs saját hitelesítése (lásd a dokumentáció *Hálózat és biztonság* részét).

## 2.2.0 — 2026-11-06

**Frissítve — mcp-proxy 0.14.0**

Az SSE végpontot az `mcp-proxy` szolgálja ki, ez most 0.11.0-ról 0.14.0-ra frissült (biztonsági javítások a függőségeiben, megbízhatóbb kapcsolatok). A 0.13.3 óta csak az általa ismert hostnévre címzett kérésekre válaszol (védelem a DNS rebinding ellen), minden másra `421 Misdirected Request` a válasz. Az alábbi változások nélkül a frissítés után a Home Assistant nem érte volna el az add-ont.

- Az add-on mostantól lekéri a Supervisortól a gép IP-címeit és hostnevét, valamint a saját belső hostnevét és IP-címét, és ezeket bármelyik porton elfogadja, így a `http://<ha-ip>:42783/sse` és a `http://<add-on hostnév>:42783/sse` továbbra is működik, átírt host porttal is. Az IP-címekhez az add-on mostantól használja a Supervisor API-t (`hassio_api`, alap szerepkör).
- **Új opció: `allowed_hosts`** — ha a Home Assistant más névvel éri el az add-ont (DNS név, reverse proxy), azt itt add meg.
- Az elfogadott hostneveket az add-on naplója induláskor kiírja.

Az `mcp` 2.x frissítés egyelőre vár: az `mcp-proxy` még nem támogatja.

## 2.1.2 — 2026-10-23

**Javítva — nem kell minden újraindítás után újra bejelentkezni**

Az add-on újraindítása után (frissítés, a Home Assistant újraindítása) a bejelentkezés gyakran elveszett, és a Kifli MCP oldal újra bejelentkezést kért. Az MCP SDK induláskor betölti a mentett tokent, de a lejáratát nem, ezért egy már lejárt hozzáférési tokent küldött; a szerver 401-et adott, az SDK pedig 401-re új bejelentkezést indít ahelyett, hogy a meglévő frissítő tokent használná.

- A token lejárata és az identity szerver adatai mostantól a token mellé mentődnek, így újraindítás után a lejárt tokent a frissítő tokennel újítja meg, új bejelentkezés nélkül.
- A korábbi verziók által (lejárat nélkül) mentett tokent az első induláskor egyszer megújítja; az identity szerver adatait ugyanúgy keresi meg, mint az SDK.
- Ha a megújítás nem lehetséges (pl. maga a frissítő token is lejárt), a korábbiakhoz hasonlóan bejelentkezést kér.

## 2.1.1 — 2026-10-23

**Biztonság — az MCP Python SDK 1.30.0-ra frissült**

Az add-on az `mcp` 1.26.0-n futott, amire nyitott biztonsági figyelmeztetések vannak (ebből három magas súlyosságú): [GHSA-jpw9-pfvf-9f58](https://github.com/advisories/GHSA-jpw9-pfvf-9f58), [GHSA-vj7q-gjh5-988w](https://github.com/advisories/GHSA-vj7q-gjh5-988w), [GHSA-hvrp-rf83-w775](https://github.com/advisories/GHSA-hvrp-rf83-w775) és [GHSA-84m7-p3x7-pcfv](https://github.com/advisories/GHSA-84m7-p3x7-pcfv). A Python-függőségek verziója mostantól egy helyen van (`requirements.txt`), közösen az add-onnak és a teszteknek, így a biztonsági frissítések magát az add-ont frissítik.

**Javítva — a funkciólista változásáról szóló jelzés már nem vész el**

Ha egy funkció megjelenésekor vagy megszűnésekor a Home Assistant épp nem volt elérhető, az értesítés és a `kifli_mcp_new_tool` / `kifli_mcp_removed_tool` események elvesztek. Most megmaradnak, és a következő eszközlistázáskor újra kimennek; az értesítést és az eseményeket külön próbálja újra, így csak az megy ki újra, ami nem sikerült. Minden jelzés külön értesítés lett, így egy későbbi nem írja felül a korábbi, még olvasatlan értesítést.

**Javítva — a schema shim már nem lazít az eszközök paraméterkorlátain**

A shim az upstream eszközök sémáit olyan alakra írja át, amit a Home Assistant és az LLM API-k elfogadnak. Néhány esetben az átírt séma olyan értéket is megengedett, amit az eredeti nem:

- **`allOf`:** csak az első rész maradt meg, így a többi rész korlátai elvesztek (pl. egy legalább 1 értékű mennyiség 0 is lehetett). Most minden rész számít: a szigorúbb alsó és felső határ, az összes kötelező mező és tulajdonság megmarad, az enumokból a metszet.
- **Draft-04-es kizáró határ** (`"minimum": 0, "exclusiveMinimum": true`): a kizárás elveszett, így a 0 is megengedett lett. Egésznél a határ most a következő egész szám (`minimum: 1`). Tört számnál a határ inkluzív marad, mert a kizáró alakot pont a Home Assistant konvertere rontja el (lásd 1.2.1).
- **Egész típusnál a nem egész kizáró határok** rossz irányba kerekítődtek (`exclusiveMaximum: 9.5`-ből `maximum: 8` lett 9 helyett).

Csak az ilyen alakot használó eszközsémákat érinti; minden más pontosan úgy alakul át, mint eddig. A CodeRabbit találta a [#4](https://github.com/v1k70rk4/ha-kifli-mcp/pull/4) review-jában.

## 2.1.0 — 2026-10-23

**Új — a Kifli-funkciók egyenként ki/be kapcsolhatók**

Így a hangasszisztens például kereshet, kosárba tehet és láthatja a rendeléseket, de fizetni, idősávot foglalni vagy rendelést lemondani nem tud.

- **Funkciók kártya** a **Kifli MCP** oldalon az oldalsávban, minden upstream eszköz mellett egy jelölőnégyzettel. A kikapcsolt funkció kimarad a Home Assistant által látott listából, **és hívásra is elutasítja** az add-on, így akkor sem használható, ha valaki közvetlenül az SSE portra csatlakozik.
- Mentéskor a HA MCP-integráció újratöltődik, a változás másodperceken belül él. Ha az újratöltés nem sikerül, az oldal ezt jelzi, nem sikert.
- **Frissítéskor semmi nem tűnik el:** az első induláskor minden épp elérhető funkció bekapcsolt.
- **Új vagy megszűnt upstream funkcióról egyszer szól:** állandó értesítés, valamint `kifli_mcp_new_tool` / `kifli_mcp_removed_tool` esemény automatizáláshoz. Az új funkció **kikapcsolva** érkezik, hacsak az új `new_tools_enabled` opció nincs bekapcsolva.
- Ha egy funkció egy időre eltűnik az upstreamről, visszatéréskor megtartja a ki/be állapotát.
- Ha a beállításfájl (`/data/tool_settings.json`) valaha megsérülne, nem kapcsol be minden, hanem minden funkciót újnak tekint: az alapértelmezett `new_tools_enabled: false` mellett kikapcsolva érkeznek, értesítéssel. A hibás fájl `tool_settings.corrupt` néven megmarad.
- `country: hu` esetén az oldalon magyar eszközleírások látszanak (a modell továbbra is az eredeti leírást kapja).
- Dokumentáció: az SSE portnak nincs saját hitelesítése – a *Hálózat és biztonság* rész leírja, hogyan tartható belső használatban.

Köszönjük [@wenandras](https://github.com/wenandras) funkcióját és a Home Assistant Greenen, éles fiókkal végzett tesztet ([#3](https://github.com/v1k70rk4/ha-kifli-mcp/pull/3)).

## 2.0.1 — 2026-10-22

**Javítva — az add-on nem buildelt aarch64-en (pl. Home Assistant Green)**

A Dockerfile a `BUILD_FROM`-ban alapértelmezésként az `amd64` alapképet használta. Az add-onnak nincs `build.yaml`-ja (a mostani Supervisor elavultnak jelzi), így a Supervisor csak a `BUILD_ARCH`-ot adja át, ARM-on pedig ezzel állt meg a build:

```
ERROR: failed to solve: ghcr.io/home-assistant/amd64-base:latest: ... no match for platform in manifest: not found
```

- Az alapkép most a `BUILD_ARCH`-ból képződik (`ghcr.io/home-assistant/${BUILD_ARCH}-base:latest`), így az `amd64` és az `aarch64` is a saját alapképére épül.
- `amd64`-en nincs változás.

Köszönjük [@wenandras](https://github.com/wenandras) javítását és a Home Assistant Greenen végzett tesztet ([#1](https://github.com/v1k70rk4/ha-kifli-mcp/pull/1)).

## 2.0.0 — 2026-10-16

**Törő változás — a bejelentkezés OAuth lett; az `email` / `password` opciók megszűntek**

2026 októberében a Rohlik Group kikapcsolta az `rhl-email` / `rhl-pass` fejléces bejelentkezést az MCP-szerverein. A végpont azóta minden kérésre ezt adja:

```
401 RHL-EMAIL/RHL-PASS header login is obsolete and no longer supported. Authenticate with OAuth instead.
```

Az 1.x-szel ez a Home Assistantban `Timeout when listing tools` hibaként jelent meg az MCP-integráción, az Assistban pedig `Error getting LLM API … not found`-ként, mert a beépített `mcp-remote` egy böngészőre várt, ami sosem jött.

- **OAuth 2.1 (PKCE) bejelentkezés** az MCP Python SDK beépített kliensével: felfedezés, dinamikus kliensregisztráció, token csere és **automatikus frissítés** (az `offline_access` scope-ot kifejezetten kérjük). A tokenek a `/data/oauth/` alatt vannak.
- **Új „Kifli MCP” oldal az oldalsávban (ingress)** a bejelentkezéshez. Az identity-szerver csak `localhost` visszahívást enged, ezért bejelentkezés után a böngésző által mutatott `http://localhost:3334/oauth/callback?code=…` címet kell bemásolni az oldalra – kétlépéses, egyszeri folyamat.
- Sikeres bejelentkezés után az add-on **maga újratölti a Home Assistant MCP-integrációját** (`homeassistant_api`), így a toolok másodperceken belül megjelennek, nem a következő 30 perces lekérdezésnél.
- Amíg nincs bejelentkezve, a shim **üres tool-listát** ad lógás helyett, így az Assist működik tovább, és az integráció nem ragad `setup_retry`-ban.
- **Eltávolítva:** Node.js és `mcp-remote` (kisebb image), a `host_network` (helyette port-mappelés), az `email` / `password` opciók (a sémában opcionális, hatástalan kulcsként maradtak, hogy a meglévő konfiguráció érvényes maradjon – töröld őket).

Frissíts, indítsd el az add-ont, nyisd meg a **Kifli MCP** oldalt az oldalsávban, jelentkezz be egyszer.

## 1.2.1 — 2026-09-09

**Javítva — Home Assistant 2026.9+ alatt eltűnt az összes MCP tool**

A Home Assistant a 2026.9-ben lecserélte a séma-konvertert (`voluptuous-openapi` → `probatio`). Az új konverter a draft 2020-12-es *szám* alakú `exclusiveMinimum` / `exclusiveMaximum` kulcsot az elavult draft-04-es *boolean* alakra írja át:

```
amit a shim küld:        {"exclusiveMinimum": 0, "type": "integer"}
amit a HA csinál belőle: {"minimum": 0, "exclusiveMinimum": true, "type": "number"}
```

A draft 2020-12 ott *számot* vár, tehát a `true` érvénytelen. Az Anthropic API pedig egyetlen hibás séma miatt a **teljes toollistát** eldobja — ezért tűnt el *az összes* tool egyszerre, ezzel a hibával:

```
tools.NN.custom.input_schema: JSON schema is invalid.
```

Három tool hordozott szám alakú kizáró határt: `add_products_to_shopping_list`, `remove_products_from_shopping_list`, `delete_shopping_list`.

- A shim mostantól normalizálja a kizáró határokat, mielőtt kiengedi őket: `integer` típusnál pontos inkluzív megfelelőre (`exclusiveMinimum: 0` → `minimum: 1`), egyéb típusnál a határt megtartva elhagyja a kulcsot.
- Mind a 61 élő toolon ellenőrizve, valódi `probatio` körrel: előtte 3 séma volt érvénytelen, utána 0, a többi 58 változatlan.
- Belső: a shim összes Ruff-hibája javítva (viselkedés nem változott).

A sémák végig érvényesek voltak — ez egy konverter-regresszió megkerülése, nem a Rohlik Group MCP hibája.

## 1.2.0 — 2026-06-25

- **Több ország támogatása.** Új `country` opció a Rohlik Group végpontokhoz: `hu` (Kifli.hu), `cz` (Rohlik.cz), `at` (Gurkerl.at), `de` (Knuspr.de), `ro` (Sezamo.ro).
- Új, opcionális `mcp_url` beállítás az ország szerinti végpont felülírására.
- Átnevezve *Rohlik Group (hu, cz, at, de, ro) MCP Connector*-ra; kétnyelvű dokumentáció.
- Ha `country` opció nélküli verzióról frissítesz, az alapértelmezés `hu`, így a meglévő beállítás változatlanul működik tovább.

## 1.1.5 — 2026-01-25

- Első publikus kiadás: Rohlik Group MCP → SSE híd a Home Assistant MCP kliensének.
- Beépített schema shim: helyi `$ref`-ek beágyazása, uniók lapítása, nem támogatott kulcsok eltávolítása, üres object `properties` javítása.
- Add-on linter: az alapértelmezett `boot` kulcs és az elavult `armv7` / `armhf` architektúrák eltávolítva.
