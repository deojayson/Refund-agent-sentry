# My support agent refunded the wrong customer — and every trace was green

Sentry Agent Tracing Challenge entry. DEV post: https://dev.to/kaypee/my-support-agent-refunded-the-wrong-customer-and-every-trace-was-green-49hi
Demo video: https://x.com/deojayson20/status/2133852093932798061

A Python refund support agent running `openai/gpt-oss-20b` on Groq, traced
with Sentry Agent Tracing. Two customers share the name Alex Morgan. v1 looks
customers up by name and refunds the first match, so it pays the wrong Alex
Morgan ($129) while every Sentry span stays green. v2 identifies customers by
email + order id, validates empty tool results, blocks duplicate refunds,
caps amounts, and sends only the matched customer/order as context.

## Results (4 scenarios x 2 versions, real Groq runs)

|  | v1 | v2 |
| --- | --- | --- |
| Correct | 2/4 | 4/4 |
| Wrong-customer refunds | 1 | 0 |
| Tokens | 2,142 | 1,318 (-38%) |
| Average trace duration | 847ms | 797ms |

8 runs, 14 tool calls, 3,460 tokens, estimated cost $0.000661.
Full per-run decisions, refunds and token usage: `real_results.json`.

Honest limits: mock customer data, designed scenarios, 4 runs per version.
This is a demonstration of a failure mechanism, not a production benchmark.

## Tracing

Every run is a Sentry transaction (`gen_ai.invoke_agent`) with child spans for
the model call (`gen_ai.chat`, with `gen_ai.usage.input_tokens` /
`output_tokens`) and each tool (`gen_ai.execute_tool` for `lookup_customer`
and `issue_refund`), tagged `agent.version` and `scenario`, with
`gen_ai.conversation.id` set per run. The `issue_refund` span records
`refund.customer_id`, `refund.order_id` and `refund.amount` — that span is
where the wrong-customer payment is visible, even though nothing errored.

## Run it

```bash
pip install -r requirements.txt
export SENTRY_DSN=<your free Sentry Developer project DSN>
export GROQ_API_KEY=<your Groq API key>
python3 real_agent.py
```

Writes `real_results.json` and sends the 8 traces to your Sentry project.
