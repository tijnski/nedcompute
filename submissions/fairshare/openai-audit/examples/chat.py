"""Call a locally configured NEDcompute gateway with the official Python SDK."""

import os

from openai import OpenAI

with OpenAI(
    base_url=os.environ["NEDCOMPUTE_BASE_URL"], api_key=os.environ["NEDCOMPUTE_API_KEY"]
) as client:
    print([model.id for model in client.models.list()])
    payload = [
        {
            "role": "user",
            "content": "Beschrijf een fictief voorbeeld van gedeelde rekencapaciteit.",
        }
    ]
    raw = client.chat.completions.with_raw_response.create(
        model="nedcompute-auto", messages=payload, max_completion_tokens=64
    )
    print(raw.parse().choices[0].message.content)
    print(raw.headers["x-nedcompute-receipt"])
    with client.chat.completions.create(
        model="nedcompute-auto", messages=payload, stream=True
    ) as stream:
        for chunk in stream:
            if chunk.choices:
                print(chunk.choices[0].delta.content or "", end="", flush=True)
    print()
