export function errorMessage(error: unknown): string {
  if (typeof error === "object" && error !== null && "response" in error) {
    const response=(error as {response?:{data?:{detail?:unknown}}}).response;
    const detail=response?.data?.detail;
    if(typeof detail==="string")return detail;
    if(Array.isArray(detail))return detail.map(item=>{
      if(typeof item!=="object"||item===null)return "Invalid request field";
      const field=item as {loc?:unknown[];msg?:unknown};
      return `${Array.isArray(field.loc)?field.loc.filter(part=>part!=="body").join(".")+": ":""}${typeof field.msg==="string"?field.msg:"Invalid value"}`;
    }).join(" · ");
    return "The request failed.";
  }
  if (typeof error === "object" && error !== null && "code" in error) {
    const code = String((error as {code?:unknown}).code);
    if (code === "ECONNABORTED" || code === "ETIMEDOUT") return "The backend request timed out.";
  }
  if (typeof error === "object" && error !== null && "message" in error) {
    const message = String((error as {message?:unknown}).message);
    if (message === "Network Error") return "The backend could not be reached. Check the URL, server status, and CORS policy.";
    return message;
  }
  return error instanceof Error?error.message:"Unexpected error";
}
