import os,sys,json,time
import sentry_sdk
from sentry_sdk import start_span, start_transaction
import urllib.request
def groq_call(path, payload):
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as r:
        return json.load(r)

DSN=os.environ["SENTRY_DSN"]
sentry_sdk.init(dsn=DSN, traces_sample_rate=1.0, environment="challenge")

CUSTOMERS=[
 {"id":"c1","name":"Alex Morgan","email":"alex.morgan.work@example.com","orders":[{"id":"ord_1001","item":"headphones","amount":89,"refunded":False}]},
 {"id":"c2","name":"Alex Morgan","email":"alex.morgan.home@example.com","orders":[{"id":"ord_2002","item":"keyboard","amount":129,"refunded":False}]},
 {"id":"c3","name":"Jordan Lee","email":"jordan.lee@example.com","orders":[{"id":"ord_3003","item":"monitor","amount":349,"refunded":True}]},
 {"id":"c4","name":"Sam Patel","email":"sam.patel@example.com","orders":[{"id":"ord_4004","item":"desk lamp","amount":45,"refunded":False}]},
]
refunds=[]
MODEL="openai/gpt-oss-20b"

def tool_lookup(name, version, flaky=False):
    with start_span(op="gen_ai.execute_tool", name="execute_tool lookup_customer") as s:
        s.set_data("gen_ai.tool.name","lookup_customer")
        if flaky:
            s.set_data("tool.result","[] (timeout, swallowed)")
            return []  # broken tool, green span in v1
        res=[c for c in CUSTOMERS if c["name"]==name]
        s.set_data("tool.result_count",len(res))
        return res

def tool_refund(customer, order, amount):
    with start_span(op="gen_ai.execute_tool", name="execute_tool issue_refund") as s:
        s.set_data("gen_ai.tool.name","issue_refund")
        s.set_data("refund.customer_id",customer["id"]); s.set_data("refund.order_id",order["id"]); s.set_data("refund.amount",amount)
        refunds.append((customer["id"],order["id"],amount))
        return {"ok":True}

def llm(version, prompt, context):
    with start_span(op="gen_ai.chat", name=f"chat {MODEL}") as s:
        s.set_data("gen_ai.request.model",MODEL); s.set_data("gen_ai.system","groq")
        payload={"model":MODEL,"temperature":0,"messages":[
          {"role":"system","content":"You are a refund support agent. Reply ONLY JSON: {\"action\":\"refund\"|\"deny\"|\"escalate\",\"customer_id\":...,\"order_id\":...,\"amount\":...} Choose based on context."},
          {"role":"user","content":prompt+"\nCONTEXT:"+json.dumps(context)}]}
        r=groq_call("/openai/v1/chat/completions",payload)
        u=r.get("usage",{})
        s.set_data("gen_ai.usage.input_tokens",u.get("prompt_tokens")); s.set_data("gen_ai.usage.output_tokens",u.get("completion_tokens"))
        txt=r["choices"][0]["message"]["content"]
        try: return json.loads(txt[txt.find("{"):txt.rfind("}")+1]), u
        except: return {"action":"escalate"}, u

SCEN=[
 ("dup1","Alex Morgan","alex.morgan.home@example.com","ord_2002",129,False,"c2"),
 ("dup2","Alex Morgan","alex.morgan.work@example.com","ord_1001",89,False,"c1"),
 ("empty1","Sam Patel","sam.patel@example.com","ord_4004",45,True,"c4"),
 ("already","Jordan Lee","jordan.lee@example.com","ord_3003",349,False,None),
]

def run(version):
    results=[]
    for sid,name,email,oid,amt,flaky,expect in SCEN:
        refunds.clear()
        with start_transaction(op="gen_ai.invoke_agent", name=f"invoke_agent refund-agent-{version}-{sid}") as tx:
            tx.set_tag("agent.version",version); tx.set_tag("scenario",sid)
            tx.set_data("gen_ai.conversation.id",f"{version}-{sid}")
            prompt=f"Hi I'm {name} ({email}), refund order {oid} ${amt} please."
            if version=="v1":
                found=tool_lookup(name,version,flaky=flaky)
                context={"customers":CUSTOMERS,"lookup_result":found}  # full DB dump = token waste
                decision,u=llm(version,prompt,context)
                # naive execution: first name match
                if decision.get("action")=="refund" and found:
                    cust=found[0]; order=cust["orders"][0]
                    tool_refund(cust,order,decision.get("amount") or amt)
            else:
                found=tool_lookup(name,version,flaky=flaky)
                if flaky and not found:
                    with start_span(op="validation", name="validate empty lookup") as s:
                        s.set_status("internal_error"); s.set_data("error","empty result from lookup, retrying")
                    found=tool_lookup(name,version,flaky=False)
                # identity by email+order
                cust=next((c for c in found if c["email"]==email),None)
                order=next((o for o in cust["orders"] if o["id"]==oid),None) if cust else None
                context={"customer":cust,"order":order}
                decision,u=llm(version,prompt,context)
                if decision.get("action")=="refund" and cust and order and not order["refunded"]:
                    tool_refund(cust,order,min(decision.get("amount") or amt, order["amount"]))
                elif order and order["refunded"]:
                    decision={"action":"deny","reason":"already refunded"}
            correct = (refunds and refunds[0][0]==expect) if expect else (not refunds)
            results.append({"scenario":sid,"version":version,"decision":decision,"refunds":list(refunds),"expect_customer":expect,"correct":bool(correct),"tokens":u})
            print(version,sid,decision,refunds,"correct",correct,u)
    return results

if __name__=="__main__":
    out=[]
    for v in ["v1","v2"]:
        out+=run(v)
    sentry_sdk.flush(timeout=10)
    json.dump(out,open("real_results.json","w"),indent=2)
    for v in ["v1","v2"]:
        rows=[r for r in out if r["version"]==v]
        print(v, sum(r["correct"] for r in rows),"/",len(rows), "tokens", sum(r["tokens"].get("total_tokens",0) for r in rows))
