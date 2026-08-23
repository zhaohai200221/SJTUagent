// 所有 HTTP 请求共用这一层，组件不需要重复处理非 2xx 响应。
export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  // Gateway 错误统一使用 FastAPI 的 detail 字段；解析失败时回退到状态文本。
  const response = await fetch(path, options);
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new ApiError(body.detail || response.statusText, response.status);
  }
  return (await response.json()) as T;
}

export function jsonRequest(method: string, body: unknown): RequestInit {
  // 集中设置 JSON 请求头，避免各动作出现协议差异。
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}
