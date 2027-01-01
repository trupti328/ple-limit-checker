"""Writes the token counts of every model call to a file, so that grading calls count toward the money limit too.

A callback for the model proxy. Both the agent and the contest's marking model go through that proxy, and the agent
can only count its own calls. Each line holds four numbers and nothing of the request or the answer.
"""

import json
import os

from litellm.integrations.custom_logger import CustomLogger


def numbers(response) -> dict:
    usage = getattr(response, "usage", None) or (response.get("usage") if isinstance(response, dict) else None)
    if usage is None:
        return {}
    get = lambda o, k: (o.get(k) if isinstance(o, dict) else getattr(o, k, None)) or 0
    return {"input": get(usage, "prompt_tokens"), "output": get(usage, "completion_tokens"),
            "cached": get(get(usage, "prompt_tokens_details") or {}, "cached_tokens"), "total": get(usage, "total_tokens")}


class SpendLog(CustomLogger):
    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        row = numbers(response_obj)
        if row:
            with open(os.environ.get("SPEND_LOG", "spend.jsonl"), "a") as f:
                f.write(json.dumps(row) + "\n")


instance = SpendLog()
