import { useEffect } from "react";
import { Icon } from "../hub/Icon";

interface Props {
  message: string;
  onUndo: () => void;
  onDismiss: () => void;
}

export function Toast({ message, onUndo, onDismiss }: Props) {
  useEffect(() => {
    const id = setTimeout(onDismiss, 4000);
    return () => clearTimeout(id);
  }, [onDismiss]);

  return (
    <div className="toast">
      <span>{message}</span>
      <button type="button" onClick={() => { onUndo(); onDismiss(); }}>Undo</button>
      <button type="button" onClick={onDismiss} aria-label="Dismiss"><Icon name="close" size={16} /></button>
    </div>
  );
}
