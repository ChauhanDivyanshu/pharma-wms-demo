import { ClipboardList } from "lucide-react";

import { PageTitle } from "./PageTitle";

export function PendingModule({title,eyebrow,description,items}:{title:string;eyebrow:string;description:string;items:string[]}) {
  return <section className="content">
    <PageTitle eyebrow={eyebrow} title={title} caption="Frontend workspace available · backend integration pending"/>
    <article className="card pad pending-card">
      <div className="pending-label"><ClipboardList size={18}/> API NOT AVAILABLE</div>
      <p>{description}</p>
      <ul>{items.map(item=><li key={item}>{item}<span>Pending backend API</span></li>)}</ul>
      <small>No sample values or pretend actions are shown here.</small>
    </article>
  </section>;
}
