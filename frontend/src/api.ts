import type { ProgressEvent } from "./types";

function errorText(payload: unknown): string {
  if (typeof payload === "string") return payload;
  if (!payload || typeof payload !== "object")
    return "The request could not be completed.";
  const detail = (payload as { detail?: unknown }).detail;
  if (Array.isArray(detail))
    return detail
      .map((item: { msg?: string }) => item.msg ?? "Invalid input")
      .join(" ");
  if (typeof detail === "string") return detail;
  return "The request could not be completed.";
}

export async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    credentials: "include",
    headers:
      body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data: unknown = await response.json();
  if (!response.ok) throw new Error(errorText(data));
  return data as T;
}

export async function streamPlan(
  path: string,
  body: unknown,
  onEvent: (event: ProgressEvent) => void,
  signal: AbortSignal,
) {
  const response = await fetch(path, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) throw new Error(errorText(await response.json()));
  if (!response.body)
    throw new Error("Your browser could not read the planning stream.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let completed = false;
  const receive = (block: string) => {
    const data = block
      .split("\n")
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!data) return;
    const event = JSON.parse(data) as ProgressEvent;
    onEvent(event);
    if (event.type === "error")
      throw new Error(
        typeof event.data.detail === "string"
          ? event.data.detail
          : event.message,
      );
    if (event.type === "plan") completed = true;
  };
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, "\n");
      let end: number;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        receive(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
      }
      if (done) break;
    }
    if (buffer.trim()) receive(buffer);
    if (!completed)
      throw new Error(
        "Planning stopped before a complete trip was returned. Please try again.",
      );
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
