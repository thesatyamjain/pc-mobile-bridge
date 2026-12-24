export interface InstalledApp {
  id: string;
  name: string;
  app_id: string;
  folder?: string | null;
}

export interface WindowInfo {
  id: string;
  name: string;
}

export interface UIANode {
  id: string;
  kind:
    | "button"
    | "input"
    | "textarea"
    | "text"
    | "checkbox"
    | "radio"
    | "select"
    | "list"
    | "list_item"
    | "menu_item"
    | "tab_bar"
    | "tab"
    | "slider"
    | "link"
    | "window"
    | "container";
  control_type: string;
  name: string;
  enabled: boolean;
  value: string | null;
  checked: boolean | null;
  is_password: boolean;
  rect?: [number, number, number, number] | null;
  children: UIANode[];
}

export interface UISnapshot {
  window_title: string;
  has_semantic_ui: boolean;
  truncated: boolean;
  node_count: number;
  tree: UIANode | null;
}

export interface Theme {
  bg: string;
  surface: string;
  muted: string;
  ink: string;
  ink2: string;
  border: string;
  accent: string;
  accentInk: string;
  danger: string;
}
