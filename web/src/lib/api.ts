export type EquipmentCategory = {
  id: string;
  label: string;
  path: string[];
  device_count: number;
};

export type EquipmentSummary = {
  id: string;
  label: string;
  category_id: string;
  category_path: string[];
};

export type EquipmentPage = {
  items: EquipmentSummary[];
  total: number;
  page: number;
  page_size: number;
};

export type EquipmentDetail = {
  device_id: string;
  label: string;
  category_id: string;
  category_path: string[];
  fields: Record<string, string | null>;
  has_image: boolean;
  image_media_type: string | null;
  image_url: string | null;
};

export type AuthSession = {
  user_id: number;
  expires_at: number;
  first_name?: string;
  last_name?: string | null;
  username?: string | null;
};

export type ChatTurn = {
  role: "user" | "assistant";
  content: string;
};

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export async function apiRequest<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      ...init,
      headers,
      credentials: "same-origin",
      cache: "no-store",
    });
  } catch {
    throw new ApiError("ارتباط با سرور برقرار نشد. اتصال را بررسی و دوباره تلاش کنید.", 0);
  }

  const contentType = response.headers.get("content-type") || "";
  const payload: unknown = contentType.includes("application/json")
    ? await response.json().catch(() => null)
    : await response.text().catch(() => "");

  if (init.signal?.aborted) {
    const abortError = new Error("Request aborted");
    abortError.name = "AbortError";
    throw abortError;
  }

  if (!response.ok) {
    const detail =
      typeof payload === "object" &&
      payload !== null &&
      "detail" in payload &&
      typeof payload.detail === "string"
        ? payload.detail
        : "درخواست انجام نشد. کمی بعد دوباره تلاش کنید.";
    throw new ApiError(detail, response.status);
  }

  return payload as T;
}

export type FaqContent = Record<string, string>;

export type LinkLayoutItem = {
  label: string;
  key: string;
};

export type EducationContent = {
  sensors: Record<string, string>;
  components: Record<string, string>;
  sensors_layout: LinkLayoutItem[][];
  components_layout: LinkLayoutItem[][];
};
