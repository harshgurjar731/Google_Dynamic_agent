/**
 * Confirms deleting a deployed workflow package from the server (optionally stopping containers and
 * removing volumes or images). The deletion runs as a logged command. The server refuses
 * directories without `manifest.json`, and keeps the files if `compose down` fails.
 */
import { useState } from "react";
import { Loader2, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { errorMessage } from "@/api/client";
import { remoteServersApi, type RemoteServer } from "@/api/remoteServers";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";

export function DeleteRemoteWorkflowDialog({
  open,
  onOpenChange,
  server,
  workflow,
  onStarted,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  server: RemoteServer;
  workflow: string;
  onStarted?: ((deploymentId: number) => void) | undefined;
}) {
  const [confirm, setConfirm] = useState("");
  const [stop, setStop] = useState(true);
  const [volumes, setVolumes] = useState(false);
  const [images, setImages] = useState(false);
  const [busy, setBusy] = useState(false);

  const remove = async () => {
    setBusy(true);
    try {
      const d = await remoteServersApi.deleteWorkflow(server.id, {
        workflow,
        confirm,
        stop_containers: stop,
        remove_volumes: volumes,
        remove_images: images,
      });
      toast.success(`Deleting ${workflow} from ${server.name}…`);
      onStarted?.(d.id);
      onOpenChange(false);
      setConfirm("");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            Delete {workflow} from {server.name}
          </DialogTitle>
          <DialogDescription>
            Removes the package folder from the server. Runs and history on this platform are kept.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2 text-sm">
          <label className="flex items-center gap-2">
            <Switch checked={stop} onCheckedChange={setStop} /> Stop and remove its containers first
          </label>
          <label className="flex items-center gap-2">
            <Switch checked={volumes} onCheckedChange={setVolumes} disabled={!stop} /> Remove its
            volumes (data is lost)
          </label>
          <label className="flex items-center gap-2">
            <Switch checked={images} onCheckedChange={setImages} disabled={!stop} /> Remove its
            images
          </label>
          <p className="pt-2 text-muted-foreground">
            Type <span className="font-mono text-foreground">{workflow}</span> to confirm.
          </p>
          <Input
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            placeholder={workflow}
          />
        </div>
        <DialogFooter>
          <Button
            variant="destructive"
            disabled={confirm !== workflow || busy}
            onClick={() => void remove()}
          >
            {busy ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
