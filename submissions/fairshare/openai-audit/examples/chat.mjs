import OpenAI from "openai";

const client = new OpenAI({
  baseURL: process.env.NEDCOMPUTE_BASE_URL,
  apiKey: process.env.NEDCOMPUTE_API_KEY,
  maxRetries: 0,
});
console.log((await client.models.list()).data.map(model => model.id));
const request = {
  model: "nedcompute-auto",
  messages: [{role: "user", content: "Geef een fictief voorbeeld van publieke dienstverlening."}],
  max_completion_tokens: 64,
};
const { data, response } = await client.chat.completions.create(request).withResponse();
console.log(data.choices[0].message.content, response.headers.get("x-nedcompute-receipt"));
const stream = await client.chat.completions.create({...request, stream: true});
for await (const chunk of stream) {
  process.stdout.write(chunk.choices[0]?.delta.content ?? "");
}
console.log();
