import React, { useEffect, useState } from "react";
import { Platform, Pressable, ScrollView, StyleSheet, Switch, Text, TextInput, View } from "react-native";
import { Theme, UIANode } from "./types";

interface Props {
  node: UIANode;
  theme: Theme;
  onAction: (nodeId: string, action: "invoke" | "toggle" | "set_value", value?: string) => void;
}

function InputControl({ node, theme, onAction }: Props) {
  const [draft, setDraft] = useState(node.value ?? "");
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (!focused && node.value !== null && node.value !== undefined) {
      setDraft(node.value);
    }
  }, [node.value, focused]);

  const submit = () => onAction(node.id, "set_value", draft);

  return (
    <View style={styles.inputRowWrap}>
      {!!node.name && <Text style={[styles.label, { color: theme.ink2 }]}>{node.name}</Text>}
      <View style={styles.inputRow}>
        <TextInput
          style={[
            styles.input,
            {
              backgroundColor: theme.muted,
              borderColor: focused ? theme.accent : "transparent",
              color: theme.ink,
            },
          ]}
          value={draft}
          onChangeText={setDraft}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          onSubmitEditing={submit}
          returnKeyType="done"
          placeholder={node.name || "Enter text"}
          placeholderTextColor={theme.ink2}
          secureTextEntry={node.is_password}
          editable={node.enabled}
        />
        <Pressable
          disabled={!node.enabled}
          onPress={submit}
          style={({ pressed }) => [
            styles.primaryBtn,
            {
              backgroundColor: theme.accent,
              opacity: !node.enabled ? 0.4 : pressed ? 0.82 : 1,
            },
          ]}
        >
          <Text style={[styles.btnText, { color: theme.accentInk }]}>Set</Text>
        </Pressable>
      </View>
    </View>
  );
}

export function UIANodeView({ node, theme, onAction }: Props): React.ReactElement | null {
  if (node.kind === "button" || node.kind === "menu_item" || node.kind === "tab" || node.kind === "link") {
    if (!node.name) return null;
    return (
      <Pressable
        disabled={!node.enabled}
        onPress={() => onAction(node.id, "invoke")}
        style={({ pressed }) => [
          styles.btn,
          {
            backgroundColor: theme.muted,
            opacity: !node.enabled ? 0.4 : pressed ? 0.72 : 1,
          },
        ]}
      >
        <Text style={[styles.btnText, { color: theme.ink }]} numberOfLines={1}>
          {node.name}
        </Text>
      </Pressable>
    );
  }

  if (node.kind === "checkbox" || node.kind === "radio") {
    return (
      <View style={[styles.inlineRow, { backgroundColor: theme.muted }]}>
        <Text style={[styles.bodyText, { color: theme.ink, flex: 1 }]} numberOfLines={2}>
          {node.name || node.kind}
        </Text>
        <Switch
          disabled={!node.enabled}
          value={Boolean(node.checked)}
          onValueChange={() => onAction(node.id, node.kind === "checkbox" ? "toggle" : "invoke")}
          trackColor={{ false: theme.border, true: theme.accent }}
          thumbColor={Platform.OS === "android" ? "#FFFFFF" : undefined}
        />
      </View>
    );
  }

  if (node.kind === "input" || node.kind === "textarea") {
    return <InputControl node={node} theme={theme} onAction={onAction} />;
  }

  if (node.kind === "select" || node.kind === "slider") {
    const label = node.name || (node.kind === "select" ? "Select" : "Slider");
    return (
      <Pressable
        disabled={!node.enabled}
        onPress={() => onAction(node.id, "invoke")}
        style={({ pressed }) => [
          styles.inlineRow,
          { backgroundColor: theme.muted, opacity: !node.enabled ? 0.4 : pressed ? 0.75 : 1 },
        ]}
      >
        <Text style={[styles.bodyText, { color: theme.ink, flex: 1 }]} numberOfLines={1}>
          {label}
        </Text>
        <Text style={[styles.label, { color: theme.accent }]}>{node.value ?? "Open"}</Text>
      </Pressable>
    );
  }

  if (node.kind === "list_item") {
    return (
      <Pressable
        disabled={!node.enabled}
        onPress={() => onAction(node.id, "invoke")}
        style={({ pressed }) => [
          styles.listRow,
          { backgroundColor: theme.muted, opacity: !node.enabled ? 0.4 : pressed ? 0.75 : 1 },
        ]}
      >
        <Text style={[styles.btnText, { color: theme.ink }]} numberOfLines={2}>
          {node.name || "Item"}
        </Text>
      </Pressable>
    );
  }

  if (node.kind === "text") {
    if (!node.name) return null;
    return <Text style={[styles.bodyText, { color: theme.ink }]}>{node.name}</Text>;
  }

  const rendered = node.children
    .map((child) => <UIANodeView key={child.id} node={child} theme={theme} onAction={onAction} />)
    .filter(Boolean);

  if (rendered.length === 0) return null;

  if (node.kind === "tab_bar") {
    return (
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.tabStrip}>
        {rendered}
      </ScrollView>
    );
  }

  if (rendered.length === 1 && node.kind === "container") return rendered[0] as React.ReactElement;

  // Group sibling nodes that share the same horizontal row on PC into a responsive mobile row.
  const rows: Array<{ key: string; items: Array<{ node: UIANode; el: React.ReactElement }> }> = [];
  const visiblePairs: Array<{ node: UIANode; el: React.ReactElement }> = [];
  for (const child of node.children) {
    const el = <UIANodeView key={child.id} node={child} theme={theme} onAction={onAction} />;
    if (el) visiblePairs.push({ node: child, el });
  }

  const ROW_TOLERANCE_PX = 18;
  for (const pair of visiblePairs) {
    const r = pair.node.rect;
    const cy = r ? (r[1] + r[3]) / 2 : null;
    const last = rows[rows.length - 1];
    const lastR = last?.items[0]?.node.rect;
    const lastCy = lastR ? (lastR[1] + lastR[3]) / 2 : null;
    if (
      last &&
      cy !== null &&
      lastCy !== null &&
      Math.abs(cy - lastCy) <= ROW_TOLERANCE_PX &&
      pair.node.kind !== "container" &&
      last.items[0].node.kind !== "container"
    ) {
      last.items.push(pair);
    } else {
      rows.push({ key: pair.node.id, items: [pair] });
    }
  }

  return (
    <View style={[styles.group, { backgroundColor: theme.surface }]}>
      {rows.map((row) =>
        row.items.length > 1 ? (
          <View key={row.key} style={styles.spatialRow}>
            {row.items.map((item) => (
              <View key={item.node.id} style={styles.spatialCell}>
                {item.el}
              </View>
            ))}
          </View>
        ) : (
          <React.Fragment key={row.key}>{row.items[0].el}</React.Fragment>
        )
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  group: {
    borderRadius: 14,
    padding: 12,
    gap: 10,
  },
  spatialRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
  },
  spatialCell: {
    flex: 1,
    minWidth: 64,
  },
  tabStrip: {
    gap: 8,
    paddingVertical: 2,
  },
  btn: {
    minHeight: 44,
    paddingHorizontal: 16,
    borderRadius: 11,
    alignItems: "center",
    justifyContent: "center",
  },
  primaryBtn: {
    minHeight: 44,
    paddingHorizontal: 18,
    borderRadius: 11,
    alignItems: "center",
    justifyContent: "center",
  },
  listRow: {
    minHeight: 46,
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderRadius: 11,
    justifyContent: "center",
  },
  btnText: {
    fontSize: 15,
    fontWeight: "600",
    letterSpacing: -0.2,
  },
  inlineRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    minHeight: 46,
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 11,
  },
  bodyText: {
    fontSize: 15,
    lineHeight: 21,
  },
  label: {
    fontSize: 13,
    fontWeight: "600",
  },
  inputRowWrap: {
    gap: 6,
  },
  inputRow: {
    flexDirection: "row",
    gap: 8,
    alignItems: "center",
  },
  input: {
    flex: 1,
    minHeight: 44,
    borderWidth: 1.5,
    borderRadius: 11,
    paddingHorizontal: 14,
    fontSize: 15,
  },
});
