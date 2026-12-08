import type { ReactNode } from "react";

export function PageTitle({ eyebrow, title, caption, action }: {eyebrow:string;title:string;caption:string;action?:ReactNode}) {
  return <div className="page-title"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{caption}</p></div>{action}</div>;
}
