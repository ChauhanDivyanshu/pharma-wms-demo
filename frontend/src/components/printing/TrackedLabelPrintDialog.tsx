import { LabelPrintDialog } from "./LabelPrintDialog";
import { recordLabelPrintResult, recordLabelPrintSubmission } from "../../services/labelData";
import type { PrintLabelJob } from "../../services/printer";

export function TrackedLabelPrintDialog({jobs, onClose}: {jobs: PrintLabelJob[]; onClose: () => void}) {
  return <LabelPrintDialog jobs={jobs} onClose={onClose}
    onSubmitted={recordLabelPrintSubmission} onResult={recordLabelPrintResult}/>;
}
