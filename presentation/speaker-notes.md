# D4 presentation: speaker notes

Slides: [D4-presentation.pdf](D4-presentation.pdf)

## 1. Intelligent Product Search for Online Boutiques

Hello, we are presenting Intelligent Product Search, Project Option B. We took Google’s Online Boutique and migrated one of its microservices, the product catalog, to an AI agent. We did it the way you’d do it in production: behind a strangler facade, with a canary release, cost monitoring and a rollback path. The example on the right is the whole idea: a shopper types the way they talk, with typos and a budget. Keyword search finds nothing; our agent finds the dress.

## 2. Product search that understands shoppers

Our service is product search for an online store. Online Boutique already has a search operation, SearchProducts, but it only matches the exact words typed. A typo, an occasion or a budget gives nothing. On our test set it found the right product only 20 percent of the time. Our version keeps exactly the same API, so nothing that calls it has to change, but the search is now decided by an AI agent that understands what the shopper means, searches the catalog with tools, and is checked so it never invents a product.

## 3. A strangler facade in front of the product catalog

Everything runs on GKE Autopilot. The key idea is the strangler facade. Every Online Boutique service already calls the product catalog at the same address. We pointed that Kubernetes Service at our facade, so no caller changes. For each request the facade picks v1, the original Go microservice, or v2, our AI agent, based on the canary share. v2 has exactly the same gRPC API. It asks Gemini on Vertex AI to decide, uses v1’s catalog as its tools, and writes its context to Firestore. All Google access uses Workload Identity, so there are no keys anywhere.

## 4. Microservice vs agent, and what sits between them

Here are the components and the patterns behind them. v1 is the original microservice. v2 is a tool-using agent with the same API; only search is migrated, the rest is delegated to v1, which is the essence of the strangler pattern. The facade is the strangler facade and canary router, and it degrades gracefully: if v2 fails, the shopper still gets v1’s answer. The frontend sends the session so each shopper stays on one version. Firestore stores the agent’s decisions. Importantly, a client cannot tell which version answered.

## 5. How v2 decides a search

This is what makes v2 an agent rather than a wrapper. Gemini gets the query and three tools. It decides how to search, with which keywords, colours and budget, calls the catalog tool once, and then must hand in its answer through a submit tool. Our code then keeps a product only if it really exists, was actually returned by a tool in this request, and fits the budget. That last step is why it never shows an invented product. We use Gemini 3.1 Flash-Lite with minimal thinking: two calls of about a second each.

## 6. What is stored where, and who reads it

The existing Online Boutique data model is unchanged: products and money in the catalog file, which we grew to 51 products, and cart items in Redis. What we added is the agent context, in Firestore, our NoSQL store. Every v2 search writes one document: what the shopper typed, how the agent understood it, which tools it called, which products it returned or dropped, and its tokens and cost. That gives us an audit trail for every AI decision and the per-request cost figures. The canary share lives in a ConfigMap and the metrics in Prometheus.

## 7. Four steps, and nothing that calls the catalog changes

Our migration method is the strangler fig pattern. First, v2 implements exactly the same protobuf API. Second, the facade takes over the address everyone already calls, so callers don’t change. Third, we canary in steps: 10, 25, 50, then 100 percent, with the same load at every step and criteria we fixed before starting. Fourth, at each step we either promote or roll back everything to v1. One script runs the whole canary.

## 8. Canary criteria, fixed before the canary starts

These are our quality criteria, written down before any canary step, in the four columns the project asks for: the metric, how we measure it, the threshold, and the action. Availability counts any failed gRPC call or timeout. Latency is the 95th percentile. Correctness checks every product v2 returns against v1’s own catalog: same id, name and price, because an agent can return a successful answer that is wrong. Relevance uses our 30 test searches. Cost is the model cost per request. Every step runs the same load for two minutes.

## 9. v2 finds the right product 3–4 times as often

Here is the comparison on quality, performance and cost. Relevance: keyword search found the right product in the top five for 20 percent of our test searches, v2 for 67 to 77 percent across runs, and on typo searches it went from zero to 70 to 80 percent. Data consistency was 100 percent: every product v2 returned matched v1’s catalog. The price is speed and cost: v2 takes 1.8 seconds at the 95th percentile instead of milliseconds, and about three hundredths of a cent per search. Every v2 answer that came back was correct; the misses were all requests Google refused on our free-trial account.

## 10. One promotion, and a rollback whenever v2 broke a limit

The canary runs in four steps with the same load at each, and a script decides from the criteria. Every step with real Gemini rolled back, because on our free-trial account Google refused most model calls, up to all of them on December 3. That is the canary working: availability failed, so traffic went back to v1. To show the promotion path, we ran v2 with our built-in offline test model instead of Gemini: every criterion passed and the share went from 10 to 25 percent. Then we injected a 50 percent error rate, and the 25 percent step rolled everything back to v1. Shoppers never saw an error, because the facade falls back to v1.

## 11. Docker and DevOps CI/CD

Our extra feature is Docker plus a DevOps pipeline. Every service is a Docker image. Every push runs CI on GitHub Actions: 17 tests, including gRPC end-to-end tests that start v1, v2 and the facade; the 30-query relevance check; a build of the modified Go frontend; and a check that the Kubernetes manifests render. On main, CD builds the three images, pushes them to Artifact Registry and rolls them out to GKE. It deliberately never touches the canary share. There are no keys anywhere: GitHub signs in with Workload Identity Federation.

## 12. What makes it reliable, measurable and cheap

A few techniques made this work. Function calling with a forced final tool means the model always ends with a structured answer. The grounding check stops invented products. Usage travels back in gRPC trailing metadata, so the API itself stays identical. Sticky routing hashes the session so one shopper sees one version. Fault injection lets us cause a rollback whenever we want. And an offline stand-in for the model lets every test run free.

## 13. Budget first, then cost per request for each version

We set a 100 Canadian dollar budget with email alerts before the first deployment. To separate the cost of v1 and v2, every pod carries a version label and GKE cost allocation turns those labels into cost lines in Cloud Billing. For the model, v2 counts the tokens of every Gemini call; a search uses a few hundred tokens and costs about three hundredths of a cent. The pods cost cents per hour, and we scale everything to zero between sessions.

## 14. What works and what does not

Here is the honest status. The agent works: it finds the right products far more often, including with typos, behind the exact same API, and every answer is checked against v1. The canary promotes and rolls back by itself, and cost is tracked per request. What doesn't work yet: our account is on the free trial, and Google refused a quarter of Gemini calls on November 19 and almost all of them on December 3, with a 403 that asks for a paid billing account. That alone makes v2 fail our availability gate, which is the canary doing its job. v2 is also slower, and the canary statistics live in a single facade pod.

## 15. Strengths and limitations we hit

For each cloud technology, one strength and one limitation we actually ran into. Autopilot meant no nodes to manage, but the first scale-up is slow. Vertex AI gave us function calling without any API key, but the free trial refuses some calls and preview model names disappeared. Firestore needed no server, but we write asynchronously so search stays fast. Billing gives budgets and per-label costs, but the data arrives hours later, which is why the facade also counts model cost live.

## 16. One promotion and one rollback

Now the demo. First, two searches in the shop; the page looks the same whichever version answered. Second, the operator console, where we compare v1 and v2 on the same query, with tokens and cost. Third, because our free-trial account refuses most Gemini calls, we switch v2 to the offline test model and run one canary step at 10 percent: two minutes of load, then the criteria are checked and the share goes up. Fourth, we inject a 50 percent error rate into v2 and run the next step: availability fails and the share goes back to zero. If anything goes wrong live, we have a recording of the same steps.

## 17. Thank you. Questions?

Thank you. To sum up: the agent answers through the same API as the original service, it finds the right products far more often, and the canary only lets it take traffic when availability, latency, correctness and cost all pass. We're happy to take questions.
