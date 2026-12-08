/**
 * Attaching files to a chat message (images, audio, PDF and Office documents, text). The chips
 * say how each file reaches the chosen model: "as image", "as audio", "as document", or "as text"
 * when it is converted first. An image for a model that cannot see becomes its OCR text; audio
 * the API cannot take becomes its transcript. The rules live in `app/services/attachments.py`.
 */
import { useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileAudio, FileImage, FileText, Loader2, Paperclip, X } from "lucide-react";
import { toast } from "sonner";

import { inputSupportApi } from "@/api";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { Attachment, AttachmentKind, InputSupport } from "@/types";

export const MAX_FILES = 5;
/** Mirrors the backend's UPLOAD_MAX_MB. */
export const MAX_MB = 20;

export const KIND_META: Record<string, { icon: typeof FileText; label: string }> = {
  image: { icon: FileImage, label: "image" },
  audio: { icon: FileAudio, label: "audio" },
  document: { icon: FileText, label: "document" },
  file: { icon: FileText, label: "text" },
  text: { icon: FileText, label: "text" },
};

export function useInputSupport(
  params: { model?: string; agent_id?: string; api?: "chat" | "conversations" } = {},
) {
  return useQuery({
    queryKey: ["input-support", params.model ?? "", params.agent_id ?? "", params.api ?? "chat"],
    queryFn: () => inputSupportApi.get(params),
    staleTime: 60_000,
  });
}

function modeOf(support: InputSupport | null | undefined, kind: AttachmentKind): string {
  const k = kind === "file" ? "text" : kind;
  return support?.kinds[k]?.mode ?? "native";
}

/** How the file will reach the model, in two words. */
export function how(support: InputSupport | null | undefined, kind: AttachmentKind): string {
  const mode = modeOf(support, kind);
  if (mode === "native") return `as ${KIND_META[kind]?.label ?? "file"}`;
  return "as text";
}

export function explain(support: InputSupport | null | undefined, kind: AttachmentKind): string {
  if (modeOf(support, kind) === "native") return "Sent to the model as it is.";
  if (kind === "image")
    return "This model cannot see images, so the image's text (OCR) is sent instead.";
  if (kind === "audio")
    return "This model or API cannot take audio, so its transcript is sent instead.";
  return "Converted to text before it is sent.";
}

export function AttachmentButton({
  count,
  onFiles,
  disabled,
  accept,
}: {
  count: number;
  onFiles: (files: File[]) => void;
  disabled?: boolean;
  accept?: string | undefined;
}) {
  const input = useRef<HTMLInputElement>(null);
  const pick = (list: FileList | null) => {
    const files = Array.from(list ?? []);
    if (!files.length) return;
    if (count + files.length > MAX_FILES) {
      toast.error(`At most ${MAX_FILES} files per message.`);
      return;
    }
    const ok = files.filter((f) => {
      if (f.size > MAX_MB * 1024 * 1024) {
        toast.error(`${f.name} exceeds the ${MAX_MB} MB limit.`);
        return false;
      }
      return true;
    });
    if (ok.length) onFiles(ok);
  };
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        {...(accept ? { accept } : {})}
        onChange={(e) => {
          pick(e.target.files);
          e.target.value = "";
        }}
      />
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="h-8 w-8"
        disabled={disabled || count >= MAX_FILES}
        onClick={() => input.current?.click()}
        aria-label="Attach files"
      >
        <Paperclip />
      </Button>
    </>
  );
}

export function AttachmentChipView({
  attachment,
  support,
  onRemove,
  uploading,
}: {
  attachment: Pick<Attachment, "filename" | "kind" | "preview" | "url">;
  support?: InputSupport | null | undefined;
  onRemove?: (() => void) | undefined;
  uploading?: boolean | undefined;
}) {
  const Icon = KIND_META[attachment.kind]?.icon ?? FileText;
  const converted = modeOf(support, attachment.kind) !== "native";
  return (
    <span
      title={explain(support, attachment.kind)}
      className="inline-flex max-w-[240px] items-center gap-1.5 rounded-md border border-border bg-muted/40 py-1 pr-1.5 pl-1 text-xs"
    >
      {attachment.kind === "image" && (attachment.preview || attachment.url) ? (
        <img
          src={attachment.preview || attachment.url}
          alt=""
          className="h-6 w-6 rounded object-cover"
        />
      ) : (
        <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
      )}
      <span className="truncate">{attachment.filename}</span>
      {support !== undefined && (
        <span
          className={cn(
            "shrink-0 text-[10px]",
            converted ? "text-amber-300" : "text-muted-foreground",
          )}
        >
          {how(support, attachment.kind)}
        </span>
      )}
      {uploading && <Loader2 className="h-3 w-3 animate-spin" />}
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${attachment.filename}`}
          className="text-muted-foreground hover:text-foreground"
        >
          <X className="h-3 w-3" />
        </button>
      )}
    </span>
  );
}

export interface PendingAttachment extends Pick<Attachment, "filename" | "kind" | "preview"> {
  key: string;
  uploading: boolean;
  upload?: Attachment | undefined;
}

export function PendingAttachments({
  items,
  support,
  onRemove,
}: {
  items: PendingAttachment[];
  support?: InputSupport | null | undefined;
  onRemove: (key: string) => void;
}) {
  if (!items.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {items.map((a) => (
        <AttachmentChipView
          key={a.key}
          attachment={a}
          support={support}
          uploading={a.uploading}
          onRemove={() => onRemove(a.key)}
        />
      ))}
    </div>
  );
}
