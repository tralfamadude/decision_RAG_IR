# Manual browser check

Use your existing browser manually. Do not launch/control Chrome or run browser automation during this session. The user will report the browser results. Automated validation covers the service and packaged assets; visual/interactive browser validation remains manual.

The user confirmed all manual steps, including cancellation with the exact lowercase query `hold`. The earlier normal fixture search completed too quickly to cancel; the deliberate hold case resolved that test limitation. These checks used the disposable mock-provider server and consumed no API credits.

For a running service, open its root URL, enter the separate `APP_API_KEY`, and click **Load corpora**. Select a configured corpus, enter a query, choose 1–20 passages, and click **Search**. The OpenRouter credential stays on the server. Real-service searches consume the operator's model credits; loading the page or corpora does not call the provider.

The current disposable test server is **http://127.0.0.1:9000/**, container `decisionrag-browser-check-9000` (inspect its mapping with `docker port decisionrag-browser-check-9000 9000/tcp`). Use the synthetic application key `browser-test-application-key-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`. It runs the test-image-only acceptance helper with an injected mock provider and the synthetic V1 corpus, so no API charges are incurred. Its equal mock scores test page behavior, not relevance quality. This replaces the earlier server on an automatically assigned host port.

Check these behaviors:

1. The initial page has an empty application-key field and disabled search controls. **Load corpora** with the synthetic key lists `demo` and enables search.
2. Search for `How do I replace my membership card?` with a maximum of 3. Expect three source passages, including `Request a replacement card at the membership desk.`, plus document/passage IDs, source locators, and the corpus revision/request ID.
3. Change the maximum to 1 and search again. Expect one passage. Blank/whitespace queries and counts outside 1–20 must not submit a new search.
4. Change one character of the key, click **Load corpora**, and expect an authentication error with search disabled. Restore the correct key and load again.
5. On the mock server only, search for `hold`. It deliberately waits. Click **Cancel search**; expect `Search cancelled.` and usable controls. A normal query afterward should return passages again.
6. Click **Clear key**: the key, query, and previous results clear. Reloading the page must leave the key blank and search disabled.
7. Resize the window to a narrow/mobile width. Labels, controls, passage text, and long source details should remain readable without horizontal page scrolling.

Report any unexpected behavior or browser console error text without including real credentials. Stop only the disposable test container when finished; do not stop another application or change browser tabs/profile through automation.

The mock demo occupies port 9000. Before starting a real service on that port, stop only this disposable container with `docker stop --timeout 15 decisionrag-browser-check-9000`.
