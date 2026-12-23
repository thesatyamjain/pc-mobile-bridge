import AsyncStorage from "@react-native-async-storage/async-storage";
import { CameraView, useCameraPermissions } from "expo-camera";
import * as Haptics from "expo-haptics";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  FlatList,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  useColorScheme,
  useWindowDimensions,
  View,
} from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";
import { UIANodeView } from "./src/UIANodeView";
import { InstalledApp, Theme, UISnapshot, WindowInfo } from "./src/types";

const STORAGE_URL_KEY = "pc_bridge_url";
const STORAGE_TOKEN_KEY = "pc_bridge_token";
const HUES = ["#0F766E", "#1D4ED8", "#4338CA", "#B45309", "#BE123C", "#15803D", "#6D28D9", "#0369A1"];

function tileColor(name: string): string {
  let h = 0;
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) | 0;
  return HUES[Math.abs(h) % HUES.length];
}

function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}

export default function App() {
  const scheme = useColorScheme();
  const { width } = useWindowDimensions();
  const numCols = width >= 600 ? 6 : 4;

  const theme: Theme = useMemo(
    () =>
      scheme === "dark"
        ? {
            bg: "#111315",
            surface: "#191C20",
            muted: "#22262C",
            ink: "#F1F3F5",
            ink2: "#9BA3AE",
            border: "#2C3139",
            accent: "#14B8A6",
            accentInk: "#081C1A",
            danger: "#F87171",
          }
        : {
            bg: "#F6F5F2",
            surface: "#FFFFFF",
            muted: "#EEECE7",
            ink: "#17191C",
            ink2: "#525760",
            border: "#DFDCD4",
            accent: "#0F766E",
            accentInk: "#FFFFFF",
            danger: "#B91C1C",
          },
    [scheme]
  );

  const [view, setView] = useState<"pair" | "drawer" | "ui">("pair");
  const [serverUrl, setServerUrl] = useState("");
  const [token, setToken] = useState("");
  const [scanning, setScanning] = useState(false);
  const [permission, requestPermission] = useCameraPermissions();

  const [apps, setApps] = useState<InstalledApp[]>([]);
  const [windows, setWindows] = useState<WindowInfo[]>([]);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [snapshot, setSnapshot] = useState<UISnapshot | null>(null);
  const wsRef = useRef<WebSocket | null>(null);

  const closeWs = useCallback(() => {
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
  }, []);

  const apiFetch = useCallback(
    async (path: string, options: RequestInit = {}, overrideUrl?: string, overrideToken?: string) => {
      const base = (overrideUrl ?? serverUrl).replace(/\/+$/, "");
      const tok = overrideToken ?? token;
      const res = await fetch(`${base}${path}`, {
        ...options,
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${tok}`,
          ...(options.headers || {}),
        },
      });
      if (res.status === 401) {
        closeWs();
        setView("pair");
        setError("Invalid or expired pairing token.");
        throw new Error("Unauthorized");
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json();
    },
    [serverUrl, token, closeWs]
  );

  const loadDrawer = useCallback(
    async (refresh = false, overrideUrl?: string, overrideToken?: string) => {
      setLoading(true);
      setError("");
      try {
        const [appsData, winData] = await Promise.all([
          apiFetch(`/api/apps?refresh=${refresh ? "true" : "false"}&limit=400`, {}, overrideUrl, overrideToken),
          apiFetch("/api/windows", {}, overrideUrl, overrideToken),
        ]);
        setApps(appsData.apps || []);
        setWindows(winData.windows || []);
        setView("drawer");
      } catch (e: any) {
        setError(e?.message || "Connection failed");
      } finally {
        setLoading(false);
      }
    },
    [apiFetch]
  );

  useEffect(() => {
    (async () => {
      const savedUrl = await AsyncStorage.getItem(STORAGE_URL_KEY);
      const savedTok = await AsyncStorage.getItem(STORAGE_TOKEN_KEY);
      if (savedUrl && savedTok) {
        setServerUrl(savedUrl);
        setToken(savedTok);
        loadDrawer(false, savedUrl, savedTok);
      }
    })();
    return () => closeWs();
  }, []);

  const connectWs = useCallback(
    (windowId?: string) => {
      closeWs();
      const wsBase = serverUrl.replace(/^http/i, "ws").replace(/\/+$/, "");
      const ws = new WebSocket(`${wsBase}/ws/ui?token=${encodeURIComponent(token)}`);
      wsRef.current = ws;
      ws.onopen = () => {
        if (windowId) ws.send(JSON.stringify({ type: "select_window", window_id: windowId }));
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "snapshot") {
          setSnapshot(msg);
        } else if (msg.type === "action_result" && !msg.ok) {
          setError(msg.error || "Action failed");
        }
      };
    },
    [serverUrl, token, closeWs]
  );

  const pairWith = async (urlVal: string, tokVal: string) => {
    const cleanUrl = urlVal.trim().replace(/\/+$/, "");
    const cleanTok = tokVal.trim();
    if (!cleanUrl || !cleanTok) {
      setError("Enter both PC URL and pairing token.");
      return;
    }
    await AsyncStorage.setItem(STORAGE_URL_KEY, cleanUrl);
    await AsyncStorage.setItem(STORAGE_TOKEN_KEY, cleanTok);
    setServerUrl(cleanUrl);
    setToken(cleanTok);
    await loadDrawer(false, cleanUrl, cleanTok);
  };

  const launchApp = async (appUid: string) => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    setError("");
    setSnapshot(null);
    setView("ui");
    try {
      await apiFetch(`/api/apps/${appUid}/launch`, { method: "POST" });
      setTimeout(() => connectWs(), 450);
    } catch (e: any) {
      setError(e?.message || "Launch failed");
    }
  };

  const openWindow = async (winId: string) => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    setSnapshot(null);
    setView("ui");
    await apiFetch(`/api/windows/${winId}/focus`, { method: "POST" });
    connectWs(winId);
  };

  const sendAction = (nodeId: string, action: "invoke" | "toggle" | "set_value", value?: string) => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    setError("");
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "action", node_id: nodeId, action, value: value ?? null }));
    } else {
      apiFetch("/api/ui/action", {
        method: "POST",
        body: JSON.stringify({ node_id: nodeId, action, value: value ?? null }),
      }).catch((e) => setError(e.message));
    }
  };

  const sendKey = (key: string) => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "key", key }));
    }
  };

  const filteredApps = useMemo(
    () => apps.filter((a) => !search || a.name.toLowerCase().includes(search.toLowerCase())),
    [apps, search]
  );

  return (
    <SafeAreaProvider>
      <SafeAreaView style={[styles.safe, { backgroundColor: theme.bg }]} edges={["top", "left", "right", "bottom"]}>
        {view === "pair" && (
          <View style={styles.pairWrap}>
            {scanning ? (
              <View style={styles.scannerBox}>
                <CameraView
                  style={StyleSheet.absoluteFill}
                  barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
                  onBarcodeScanned={({ data }) => {
                    try {
                      const parsed = JSON.parse(data);
                      if (parsed.url && parsed.token) {
                        setScanning(false);
                        pairWith(parsed.url, parsed.token);
                      }
                    } catch {
                      // Ignore non-bridge QR codes
                    }
                  }}
                />
                <Pressable style={[styles.btn, { backgroundColor: theme.surface, margin: 16 }]} onPress={() => setScanning(false)}>
                  <Text style={{ color: theme.ink, fontWeight: "600" }}>Cancel Scan</Text>
                </Pressable>
              </View>
            ) : (
              <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
                <Text style={[styles.h1, { color: theme.ink }]}>Pair with Windows PC</Text>
                <Text style={[styles.muted, { color: theme.ink2 }]}>
                  Scan the QR code from the PC Mobile Bridge app or enter the URL and token manually.
                </Text>
                <Pressable
                  style={[styles.btn, { backgroundColor: theme.accent, borderColor: theme.accent }]}
                  onPress={async () => {
                    if (!permission?.granted) {
                      const res = await requestPermission();
                      if (!res.granted) {
                        setError("Camera permission is required to scan the QR code.");
                        return;
                      }
                    }
                    setScanning(true);
                  }}
                >
                  <Text style={{ color: theme.accentInk, fontWeight: "700" }}>Scan PC QR Code</Text>
                </Pressable>
                <TextInput
                  style={[styles.input, { backgroundColor: theme.bg, borderColor: theme.border, color: theme.ink }]}
                  value={serverUrl}
                  onChangeText={setServerUrl}
                  placeholder="http://192.168.x.x:8765"
                  placeholderTextColor={theme.ink2}
                  autoCapitalize="none"
                  autoCorrect={false}
                />
                <TextInput
                  style={[styles.input, { backgroundColor: theme.bg, borderColor: theme.border, color: theme.ink }]}
                  value={token}
                  onChangeText={setToken}
                  placeholder="Pairing token"
                  placeholderTextColor={theme.ink2}
                  secureTextEntry
                  autoCapitalize="none"
                />
                {!!error && <Text style={{ color: theme.danger, fontSize: 13 }}>{error}</Text>}
                <Pressable
                  style={[styles.btn, { backgroundColor: theme.surface, borderColor: theme.border }]}
                  onPress={() => pairWith(serverUrl, token)}
                >
                  <Text style={{ color: theme.ink, fontWeight: "600" }}>Connect Manually</Text>
                </Pressable>
              </View>
            )}
          </View>
        )}

        {view === "drawer" && (
          <View style={{ flex: 1 }}>
            <View style={[styles.topbar, { borderBottomColor: theme.border }]}>
              <Text style={[styles.title, { color: theme.ink }]}>PC Apps</Text>
              <Pressable
                style={[styles.smallBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
                onPress={async () => {
                  closeWs();
                  await AsyncStorage.multiRemove([STORAGE_URL_KEY, STORAGE_TOKEN_KEY]);
                  setView("pair");
                }}
              >
                <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }}>Unpair</Text>
              </Pressable>
            </View>
            <View style={{ padding: 14, gap: 10 }}>
              <TextInput
                style={[styles.input, { backgroundColor: theme.surface, borderColor: theme.border, color: theme.ink }]}
                value={search}
                onChangeText={setSearch}
                placeholder="Search Windows apps..."
                placeholderTextColor={theme.ink2}
              />
              {!!error && <Text style={{ color: theme.danger, fontSize: 13 }}>{error}</Text>}
              {windows.length > 0 && (
                <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8 }}>
                  {windows.map((w) => (
                    <Pressable
                      key={w.id}
                      onPress={() => openWindow(w.id)}
                      style={[styles.smallBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
                    >
                      <Text style={{ color: theme.ink, fontWeight: "500", fontSize: 13 }} numberOfLines={1}>
                        {w.name}
                      </Text>
                    </Pressable>
                  ))}
                </ScrollView>
              )}
            </View>
            <FlatList
              key={numCols}
              data={filteredApps}
              numColumns={numCols}
              keyExtractor={(item) => item.id}
              contentContainerStyle={{ paddingHorizontal: 10, paddingBottom: 24 }}
              refreshControl={<RefreshControl refreshing={loading} onRefresh={() => loadDrawer(true)} tintColor={theme.accent} />}
              renderItem={({ item }) => (
                <Pressable onPress={() => launchApp(item.id)} style={[styles.tile, { width: `${100 / numCols}%` }]}>
                  <View style={[styles.tileIcon, { backgroundColor: tileColor(item.name) }]}>
                    <Text style={styles.tileInitials}>{initials(item.name)}</Text>
                  </View>
                  <Text style={[styles.tileLabel, { color: theme.ink }]} numberOfLines={2}>
                    {item.name}
                  </Text>
                </Pressable>
              )}
            />
          </View>
        )}

        {view === "ui" && (
          <View style={{ flex: 1 }}>
            <View style={[styles.topbar, { borderBottomColor: theme.border }]}>
              <Pressable
                style={[styles.smallBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
                onPress={() => {
                  closeWs();
                  setView("drawer");
                  loadDrawer(false);
                }}
              >
                <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }}>Drawer</Text>
              </Pressable>
              <Text style={[styles.title, { color: theme.ink }]} numberOfLines={1}>
                {snapshot?.window_title || "Connecting..."}
              </Text>
              <Pressable
                style={[styles.smallBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
                onPress={() => wsRef.current?.readyState === WebSocket.OPEN && wsRef.current.send(JSON.stringify({ type: "refresh" }))}
              >
                <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }}>Sync</Text>
              </Pressable>
            </View>

            <ScrollView contentContainerStyle={{ padding: 14, gap: 10, flexGrow: 1 }}>
              {!!error && <Text style={{ color: theme.danger, fontSize: 13 }}>{error}</Text>}
              {!snapshot ? (
                <View style={{ padding: 24, alignItems: "center", gap: 10 }}>
                  <ActivityIndicator color={theme.accent} />
                  <Text style={{ color: theme.ink2 }}>Reading active Windows UI...</Text>
                </View>
              ) : !snapshot.has_semantic_ui ? (
                <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
                  <Text style={{ color: theme.ink, fontWeight: "700", fontSize: 16 }}>No native UI controls exposed</Text>
                  <Text style={{ color: theme.ink2, lineHeight: 20 }}>
                    This window uses custom/GPU rendering (or is elevated as Administrator) and does not expose Windows UI Automation controls without video streaming.
                  </Text>
                </View>
              ) : snapshot.tree ? (
                <UIANodeView node={snapshot.tree} theme={theme} onAction={sendAction} />
              ) : null}
            </ScrollView>

            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              style={[styles.keybar, { borderTopColor: theme.border, backgroundColor: theme.bg }]}
              contentContainerStyle={{ gap: 8, paddingHorizontal: 14, paddingVertical: 10 }}
            >
              {[
                ["Enter", "{Enter}"],
                ["Tab", "{Tab}"],
                ["Back", "{Back}"],
                ["Esc", "{Esc}"],
                ["Up", "{Up}"],
                ["Down", "{Down}"],
              ].map(([label, code]) => (
                <Pressable
                  key={code}
                  onPress={() => sendKey(code)}
                  style={[styles.smallBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
                >
                  <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }}>{label}</Text>
                </Pressable>
              ))}
            </ScrollView>
          </View>
        )}
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1 },
  pairWrap: { flex: 1, justifyContent: "center", padding: 20 },
  scannerBox: { flex: 1, borderRadius: 16, overflow: "hidden", justifyContent: "flex-end" },
  card: { borderWidth: 1, borderRadius: 14, padding: 20, gap: 12 },
  h1: { fontSize: 20, fontWeight: "700" },
  muted: { fontSize: 14, lineHeight: 20 },
  topbar: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderBottomWidth: 1,
  },
  title: { flex: 1, fontSize: 17, fontWeight: "700" },
  btn: { minHeight: 46, borderRadius: 10, borderWidth: 1, alignItems: "center", justifyContent: "center", paddingHorizontal: 14 },
  smallBtn: { minHeight: 36, borderRadius: 9, borderWidth: 1, alignItems: "center", justifyContent: "center", paddingHorizontal: 12 },
  input: { minHeight: 44, borderWidth: 1, borderRadius: 10, paddingHorizontal: 12, fontSize: 15 },
  tile: { alignItems: "center", paddingVertical: 10, paddingHorizontal: 4, gap: 6 },
  tileIcon: { width: 54, height: 54, borderRadius: 15, alignItems: "center", justifyContent: "center" },
  tileInitials: { color: "#FFFFFF", fontSize: 18, fontWeight: "700" },
  tileLabel: { fontSize: 12, fontWeight: "500", textAlign: "center" },
  keybar: { maxHeight: 58, borderTopWidth: 1 },
});
