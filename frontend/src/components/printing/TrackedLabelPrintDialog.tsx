import { LabelPrintDialog } from "./LabelPrintDialog";
import { recordLabelPrintResult, recordLabelPrintSubmission } from "../../services/labelData";
import type { PrintLabelJob } from "../../services/printer";

export function TrackedLabelPrintDialog({jobs, onClose, onComplete}: {jobs: PrintLabelJob[]; onClose: () => void; onComplete?: () => Promise<void> | void}) {
  return <LabelPrintDialog jobs={jobs} onClose={onClose} onComplete={onComplete}
    onSubmitted={recordLabelPrintSubmission} onResult={recordLabelPrintResult}/>;
}
