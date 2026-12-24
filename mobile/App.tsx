import AsyncStorage from "@react-native-async-storage/async-storage";
import { CameraView, useCameraPermissions } from "expo-camera";
import * as Haptics from "expo-haptics";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  BackHandler,
  FlatList,
  Image,
  KeyboardAvoidingView,
  Modal,
  Platform,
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
import { ErrorBoundary } from "./src/ErrorBoundary";
import { UIANodeView } from "./src/UIANodeView";
import { InstalledApp, Theme, UISnapshot, WindowInfo } from "./src/types";

const STORAGE_URL_KEY = "pc_bridge_url";
const STORAGE_TOKEN_KEY = "pc_bridge_token";
const REQUEST_TIMEOUT_MS = 8000;
const HUES = ["#1D4ED8", "#0F766E", "#4338CA", "#B45309", "#BE123C", "#15803D", "#6D28D9", "#0369A1"];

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

function isValidBridgeUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function AppIconTile({
  app,
  baseUrl,
  token,
  surfaceBg,
}: {
  app: InstalledApp;
  baseUrl: string;
  token: string;
  surfaceBg: string;
}) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return (
      <View style={[styles.tileIcon, { backgroundColor: tileColor(app.name) }]}>
        <Text style={styles.tileInitials}>{initials(app.name)}</Text>
      </View>
    );
  }
  const cleanBase = baseUrl.replace(/\/+$/, "");
  return (
    <View style={[styles.tileIconWrap, { backgroundColor: surfaceBg }]}>
      <Image
        source={{
          uri: `${cleanBase}/api/apps/${app.id}/icon`,
          headers: { Authorization: `Bearer ${token}` },
        }}
        style={styles.tileImg}
        resizeMode="contain"
        onError={() => setFailed(true)}
      />
    </View>
  );
}

function BridgeApp() {
  const scheme = useColorScheme();
  const { width } = useWindowDimensions();
  const numCols = width >= 600 ? 6 : 4;

  const theme: Theme = useMemo(
    () =>
      scheme === "dark"
        ? {
            bg: "#0D0E11",
            surface: "#16181D",
            muted: "#1F2229",
            ink: "#F3F3F1",
            ink2: "#989BA4",
            border: "#292D36",
            accent: "#60A5FA",
            accentInk: "#091324",
            danger: "#F87171",
          }
        : {
            bg: "#FAF9F6",
            surface: "#FFFFFF",
            muted: "#F1EFEA",
            ink: "#141413",
            ink2: "#575651",
            border: "#E2DFD7",
            accent: "#1D4ED8",
            accentInk: "#FFFFFF",
            danger: "#DC2626",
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
  const [openFolder, setOpenFolder] = useState<{ name: string; apps: InstalledApp[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [snapshot, setSnapshot] = useState<UISnapshot | null>(null);
  const [wsStatus, setWsStatus] = useState<"connected" | "reconnecting" | "disconnected">("disconnected");

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectDelayRef = useRef(1000);
  const activeViewRef = useRef(view);
  const selectedWindowRef = useRef<string | undefined>(undefined);

  useEffect(() => {
    activeViewRef.current = view;
  }, [view]);

  const closeWs = useCallback(() => {
    if (reconnectTimerRef.current) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    if (wsRef.current) {
      wsRef.current.onclose = null;
      wsRef.current.close();
      wsRef.current = null;
    }
    setWsStatus("disconnected");
  }, []);

  const apiFetch = useCallback(
    async (path: string, options: RequestInit = {}, overrideUrl?: string, overrideToken?: string) => {
      const base = (overrideUrl ?? serverUrl).replace(/\/+$/, "");
      const tok = overrideToken ?? token;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
      try {
        const res = await fetch(`${base}${path}`, {
          ...options,
          signal: controller.signal,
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
        return await res.json();
      } catch (e: any) {
        if (e?.name === "AbortError") throw new Error("PC server timed out. Check Wi-Fi or Tailscale.");
        throw e;
      } finally {
        clearTimeout(timer);
      }
    },
    [serverUrl, token, closeWs]
  );

  useEffect(() => {
    if (view !== "ui" || wsStatus === "connected") return;
    let cancelled = false;
    const poll = async () => {
      try {
        const q = selectedWindowRef.current ? `?window_id=${encodeURIComponent(selectedWindowRef.current)}` : "";
        const snap = await apiFetch(`/api/ui/snapshot${q}`);
        if (!cancelled) {
          setSnapshot(snap);
          setError("");
        }
      } catch {
        // WS reconnect loop will keep trying
      }
    };
    poll();
    const id = setInterval(poll, 1200);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [view, wsStatus, apiFetch]);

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

  const connectWs = useCallback(
    (windowId?: string) => {
      closeWs();
      selectedWindowRef.current = windowId;
      const wsBase = serverUrl.replace(/^http/i, "ws").replace(/\/+$/, "");
      const ws = new WebSocket(`${wsBase}/ws/ui?token=${encodeURIComponent(token)}`);
      wsRef.current = ws;

      ws.onopen = () => {
        reconnectDelayRef.current = 1000;
        setWsStatus("connected");
        setError("");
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

      ws.onerror = () => {
        setWsStatus("reconnecting");
      };

      ws.onclose = (ev) => {
        if (ev.code === 4001) {
          setView("pair");
          setError("Unauthorized token.");
          setWsStatus("disconnected");
          return;
        }
        if (activeViewRef.current === "ui") {
          setWsStatus("reconnecting");
          const delay = reconnectDelayRef.current;
          reconnectDelayRef.current = Math.min(10000, delay * 2);
          reconnectTimerRef.current = setTimeout(() => {
            if (activeViewRef.current === "ui") connectWs(selectedWindowRef.current);
          }, delay);
        }
      };
    },
    [serverUrl, token, closeWs]
  );

  useEffect(() => {
    (async () => {
      const savedUrl = await AsyncStorage.getItem(STORAGE_URL_KEY);
      const savedTok = await AsyncStorage.getItem(STORAGE_TOKEN_KEY);
      if (savedUrl && savedTok && isValidBridgeUrl(savedUrl)) {
        setServerUrl(savedUrl);
        setToken(savedTok);
        loadDrawer(false, savedUrl, savedTok);
      }
    })();
    return () => closeWs();
  }, []);

  useEffect(() => {
    const sub = BackHandler.addEventListener("hardwareBackPress", () => {
      if (scanning) {
        setScanning(false);
        return true;
      }
      if (view === "ui") {
        closeWs();
        setView("drawer");
        loadDrawer(false);
        return true;
      }
      return false;
    });
    return () => sub.remove();
  }, [view, scanning, closeWs, loadDrawer]);

  const pairWith = async (urlVal: string, tokVal: string) => {
    const cleanUrl = urlVal.trim().replace(/\/+$/, "");
    const cleanTok = tokVal.trim();
    if (!isValidBridgeUrl(cleanUrl)) {
      setError("Enter a valid http:// or https:// PC URL.");
      return;
    }
    if (!cleanTok) {
      setError("Enter the pairing token.");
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
      setTimeout(() => connectWs(), 900);
    } catch (e: any) {
      setError(e?.message || "Launch failed");
    }
  };

  const openWindow = async (winId: string) => {
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
    setSnapshot(null);
    setView("ui");
    try {
      await apiFetch(`/api/windows/${winId}/focus`, { method: "POST" });
      connectWs(winId);
    } catch (e: any) {
      setError(e?.message || "Could not focus window");
    }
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

  type DrawerEntry =
    | { kind: "app"; key: string; name: string; app: InstalledApp }
    | { kind: "folder"; key: string; name: string; apps: InstalledApp[] };

  const drawerEntries = useMemo<DrawerEntry[]>(() => {
    if (search.trim()) {
      return filteredApps.map((a) => ({ kind: "app", key: a.id, name: a.name, app: a }));
    }
    const folderMap = new Map<string, InstalledApp[]>();
    const entries: DrawerEntry[] = [];
    for (const a of apps) {
      if (a.folder) {
        const list = folderMap.get(a.folder) || [];
        list.push(a);
        folderMap.set(a.folder, list);
      } else {
        entries.push({ kind: "app", key: a.id, name: a.name, app: a });
      }
    }
    for (const [name, list] of folderMap.entries()) {
      entries.push({ kind: "folder", key: `folder:${name}`, name, apps: list });
    }
    entries.sort((x, y) => x.name.localeCompare(y.name));
    return entries;
  }, [apps, filteredApps, search]);

  return (
    <SafeAreaProvider>
      <SafeAreaView style={[styles.safe, { backgroundColor: theme.bg }]} edges={["top", "left", "right", "bottom"]}>
        <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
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
                        // Ignore unrelated QR codes
                      }
                    }}
                  />
                  <Pressable
                    style={[styles.btn, { backgroundColor: theme.surface, margin: 16 }]}
                    onPress={() => setScanning(false)}
                  >
                    <Text style={{ color: theme.ink, fontWeight: "600" }}>Cancel Scan</Text>
                  </Pressable>
                </View>
              ) : (
                <View style={[styles.card, { backgroundColor: theme.surface }]}>
                  <Text style={[styles.h1, { color: theme.ink }]}>Pair with Windows PC</Text>
                  <Text style={[styles.muted, { color: theme.ink2 }]}>
                    Scan the QR code from PC Mobile Bridge or connect with your LAN URL.
                  </Text>
                  <Pressable
                    style={({ pressed }) => [
                      styles.btn,
                      { backgroundColor: theme.accent, opacity: pressed ? 0.85 : 1 },
                    ]}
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
                    <Text style={{ color: theme.accentInk, fontWeight: "700", fontSize: 15 }}>Scan PC QR Code</Text>
                  </Pressable>
                  <View style={[styles.divider, { backgroundColor: theme.border }]} />
                  <TextInput
                    style={[styles.input, { backgroundColor: theme.muted, color: theme.ink }]}
                    value={serverUrl}
                    onChangeText={setServerUrl}
                    placeholder="http://192.168.x.x:8765"
                    placeholderTextColor={theme.ink2}
                    autoCapitalize="none"
                    autoCorrect={false}
                    keyboardType="url"
                  />
                  <TextInput
                    style={[styles.input, { backgroundColor: theme.muted, color: theme.ink }]}
                    value={token}
                    onChangeText={setToken}
                    placeholder="Pairing token"
                    placeholderTextColor={theme.ink2}
                    secureTextEntry
                    autoCapitalize="none"
                  />
                  {!!error && <Text style={{ color: theme.danger, fontSize: 13 }}>{error}</Text>}
                  <Pressable
                    disabled={loading}
                    style={({ pressed }) => [
                      styles.btn,
                      { backgroundColor: theme.muted, opacity: loading ? 0.5 : pressed ? 0.78 : 1 },
                    ]}
                    onPress={() => pairWith(serverUrl, token)}
                  >
                    <Text style={{ color: theme.ink, fontWeight: "600" }}>
                      {loading ? "Connecting..." : "Connect Manually"}
                    </Text>
                  </Pressable>
                </View>
              )}
            </View>
          )}

          {view === "drawer" && (
            <View style={{ flex: 1 }}>
              <View style={styles.topbar}>
                <View style={{ flex: 1 }}>
                  <Text style={[styles.headerTitle, { color: theme.ink }]}>PC Apps</Text>
                  <Text style={{ color: theme.ink2, fontSize: 12 }}>
                    {apps.length} installed · {windows.length} open
                  </Text>
                </View>
                <Pressable
                  style={({ pressed }) => [
                    styles.pillBtn,
                    { backgroundColor: theme.muted, opacity: pressed ? 0.72 : 1 },
                  ]}
                  onPress={() => loadDrawer(true)}
                >
                  <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }}>Refresh</Text>
                </Pressable>
                <Pressable
                  style={({ pressed }) => [
                    styles.pillBtn,
                    { backgroundColor: theme.muted, opacity: pressed ? 0.72 : 1 },
                  ]}
                  onPress={async () => {
                    closeWs();
                    await AsyncStorage.multiRemove([STORAGE_URL_KEY, STORAGE_TOKEN_KEY]);
                    setView("pair");
                  }}
                >
                  <Text style={{ color: theme.ink2, fontWeight: "600", fontSize: 13 }}>Unpair</Text>
                </Pressable>
              </View>

              <View style={{ paddingHorizontal: 16, paddingBottom: 12, gap: 12 }}>
                <View style={[styles.searchBox, { backgroundColor: theme.muted }]}>
                  <TextInput
                    style={[styles.searchInput, { color: theme.ink }]}
                    value={search}
                    onChangeText={setSearch}
                    placeholder="Search Windows apps..."
                    placeholderTextColor={theme.ink2}
                  />
                  {!!search && (
                    <Pressable onPress={() => setSearch("")} hitSlop={8}>
                      <Text style={{ color: theme.ink2, fontWeight: "700", fontSize: 15 }}>×</Text>
                    </Pressable>
                  )}
                </View>

                {!!error && (
                  <View style={[styles.inlineErr, { backgroundColor: theme.surface, borderColor: theme.danger }]}>
                    <Text style={{ color: theme.danger, fontSize: 13, flex: 1 }}>{error}</Text>
                    <Pressable onPress={() => loadDrawer(false)}>
                      <Text style={{ color: theme.accent, fontWeight: "700", fontSize: 13 }}>Retry</Text>
                    </Pressable>
                  </View>
                )}

                {windows.length > 0 && (
                  <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8 }}>
                    {windows.map((w) => (
                      <Pressable
                        key={w.id}
                        onPress={() => openWindow(w.id)}
                        style={({ pressed }) => [
                          styles.winChip,
                          { backgroundColor: theme.surface, opacity: pressed ? 0.75 : 1 },
                        ]}
                      >
                        <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }} numberOfLines={1}>
                          {w.name}
                        </Text>
                      </Pressable>
                    ))}
                  </ScrollView>
                )}
              </View>

              <FlatList
                key={numCols}
                data={drawerEntries}
                numColumns={numCols}
                keyExtractor={(item) => item.key}
                contentContainerStyle={{ paddingHorizontal: 10, paddingBottom: 28, flexGrow: 1 }}
                refreshControl={
                  <RefreshControl refreshing={loading} onRefresh={() => loadDrawer(true)} tintColor={theme.accent} />
                }
                ListEmptyComponent={
                  !loading ? (
                    <View style={{ padding: 36, alignItems: "center", gap: 12 }}>
                      <Text style={{ color: theme.ink2, fontSize: 15 }}>No matching apps found.</Text>
                      {!!search && (
                        <Pressable
                          onPress={() => setSearch("")}
                          style={[styles.pillBtn, { backgroundColor: theme.surface }]}
                        >
                          <Text style={{ color: theme.ink, fontWeight: "600" }}>Clear search</Text>
                        </Pressable>
                      )}
                    </View>
                  ) : undefined
                }
                renderItem={({ item }) =>
                  item.kind === "folder" ? (
                    <Pressable
                      onPress={() => setOpenFolder({ name: item.name, apps: item.apps })}
                      style={({ pressed }) => [
                        styles.tile,
                        { width: `${100 / numCols}%`, opacity: pressed ? 0.7 : 1 },
                      ]}
                    >
                      <View style={[styles.folderIcon, { backgroundColor: theme.surface, borderColor: theme.border }]}>
                        {item.apps.slice(0, 4).map((sub) => (
                          <Image
                            key={sub.id}
                            source={{
                              uri: `${serverUrl.replace(/\/+$/, "")}/api/apps/${sub.id}/icon`,
                              headers: { Authorization: `Bearer ${token}` },
                            }}
                            style={styles.folderMiniImg}
                            resizeMode="contain"
                          />
                        ))}
                      </View>
                      <Text style={[styles.tileLabel, { color: theme.ink }]} numberOfLines={2}>
                        {item.name}
                      </Text>
                    </Pressable>
                  ) : (
                    <Pressable
                      onPress={() => launchApp(item.app.id)}
                      style={({ pressed }) => [
                        styles.tile,
                        { width: `${100 / numCols}%`, opacity: pressed ? 0.7 : 1 },
                      ]}
                    >
                      <AppIconTile app={item.app} baseUrl={serverUrl} token={token} surfaceBg={theme.surface} />
                      <Text style={[styles.tileLabel, { color: theme.ink }]} numberOfLines={2}>
                        {item.name}
                      </Text>
                    </Pressable>
                  )
                }
              />

              <Modal
                visible={openFolder !== null}
                transparent
                animationType="fade"
                onRequestClose={() => setOpenFolder(null)}
              >
                <Pressable style={styles.modalBackdrop} onPress={() => setOpenFolder(null)}>
                  <Pressable
                    style={[styles.folderModal, { backgroundColor: theme.surface, borderColor: theme.border }]}
                    onPress={(e) => e.stopPropagation()}
                  >
                    <View style={styles.folderModalHead}>
                      <Text style={[styles.h1, { color: theme.ink, fontSize: 18, flex: 1 }]} numberOfLines={1}>
                        {openFolder?.name}
                      </Text>
                      <Pressable
                        onPress={() => setOpenFolder(null)}
                        style={[styles.pillBtn, { backgroundColor: theme.muted }]}
                      >
                        <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }}>Close</Text>
                      </Pressable>
                    </View>
                    <ScrollView contentContainerStyle={styles.folderGrid}>
                      {(openFolder?.apps || []).map((sub) => (
                        <Pressable
                          key={sub.id}
                          onPress={() => {
                            setOpenFolder(null);
                            launchApp(sub.id);
                          }}
                          style={({ pressed }) => [styles.tile, { width: "33.33%", opacity: pressed ? 0.7 : 1 }]}
                        >
                          <AppIconTile app={sub} baseUrl={serverUrl} token={token} surfaceBg={theme.muted} />
                          <Text style={[styles.tileLabel, { color: theme.ink }]} numberOfLines={2}>
                            {sub.name}
                          </Text>
                        </Pressable>
                      ))}
                    </ScrollView>
                  </Pressable>
                </Pressable>
              </Modal>
            </View>
          )}

          {view === "ui" && (
            <View style={{ flex: 1 }}>
              <View style={[styles.topbar, { borderBottomWidth: 1, borderBottomColor: theme.border }]}>
                <Pressable
                  style={({ pressed }) => [
                    styles.pillBtn,
                    { backgroundColor: theme.muted, opacity: pressed ? 0.72 : 1 },
                  ]}
                  onPress={() => {
                    closeWs();
                    setView("drawer");
                    loadDrawer(false);
                  }}
                >
                  <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }}>Drawer</Text>
                </Pressable>
                <View style={{ flex: 1 }}>
                  <Text style={[styles.title, { color: theme.ink }]} numberOfLines={1}>
                    {snapshot ? snapshot.window_title || "Active Window" : "Connecting..."}
                  </Text>
                  {wsStatus === "reconnecting" && (
                    <Text style={{ color: theme.danger, fontSize: 11 }}>Reconnecting · HTTP fallback active</Text>
                  )}
                </View>
                <Pressable
                  style={({ pressed }) => [
                    styles.pillBtn,
                    { backgroundColor: theme.accent, opacity: pressed ? 0.8 : 1 },
                  ]}
                  onPress={() => {
                    if (wsRef.current?.readyState === WebSocket.OPEN) {
                      wsRef.current.send(JSON.stringify({ type: "refresh" }));
                    } else {
                      connectWs(selectedWindowRef.current);
                    }
                  }}
                >
                  <Text style={{ color: theme.accentInk, fontWeight: "600", fontSize: 13 }}>Sync</Text>
                </Pressable>
              </View>

              <ScrollView contentContainerStyle={{ padding: 14, gap: 10, flexGrow: 1 }}>
                {!!error && <Text style={{ color: theme.danger, fontSize: 13 }}>{error}</Text>}
                {!snapshot ? (
                  <View style={{ padding: 32, alignItems: "center", gap: 12 }}>
                    <ActivityIndicator color={theme.accent} />
                    <Text style={{ color: theme.ink2 }}>Reading active Windows UI...</Text>
                  </View>
                ) : !snapshot.has_semantic_ui ? (
                  <View style={[styles.card, { backgroundColor: theme.surface }]}>
                    <Text style={{ color: theme.ink, fontWeight: "700", fontSize: 16 }}>
                      No native UI controls exposed
                    </Text>
                    <Text style={{ color: theme.ink2, lineHeight: 20 }}>
                      This window uses custom/GPU rendering (or runs as Administrator) and does not expose Windows UI
                      Automation controls without video streaming.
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
                    style={({ pressed }) => [
                      styles.pillBtn,
                      { backgroundColor: theme.surface, opacity: pressed ? 0.72 : 1 },
                    ]}
                  >
                    <Text style={{ color: theme.ink, fontWeight: "600", fontSize: 13 }}>{label}</Text>
                  </Pressable>
                ))}
              </ScrollView>
            </View>
          )}
        </KeyboardAvoidingView>
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

export default function App() {
  return (
    <ErrorBoundary>
      <BridgeApp />
    </ErrorBoundary>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1 },
  pairWrap: { flex: 1, justifyContent: "center", padding: 20 },
  scannerBox: { flex: 1, borderRadius: 18, overflow: "hidden", justifyContent: "flex-end" },
  card: { borderRadius: 16, padding: 22, gap: 12 },
  h1: { fontSize: 22, fontWeight: "700", letterSpacing: -0.4 },
  muted: { fontSize: 14, lineHeight: 20 },
  divider: { height: 1, marginVertical: 4 },
  topbar: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingHorizontal: 16,
    paddingVertical: 12,
  },
  headerTitle: { fontSize: 22, fontWeight: "700", letterSpacing: -0.5 },
  title: { fontSize: 16, fontWeight: "700", letterSpacing: -0.2 },
  btn: { minHeight: 46, borderRadius: 12, alignItems: "center", justifyContent: "center", paddingHorizontal: 16 },
  pillBtn: { minHeight: 36, borderRadius: 10, alignItems: "center", justifyContent: "center", paddingHorizontal: 14 },
  winChip: { minHeight: 36, borderRadius: 10, alignItems: "center", justifyContent: "center", paddingHorizontal: 14 },
  searchBox: {
    flexDirection: "row",
    alignItems: "center",
    borderRadius: 12,
    paddingHorizontal: 14,
    minHeight: 44,
    gap: 8,
  },
  searchInput: { flex: 1, fontSize: 15, paddingVertical: 8 },
  input: { minHeight: 46, borderRadius: 12, paddingHorizontal: 14, fontSize: 15 },
  inlineErr: { flexDirection: "row", alignItems: "center", gap: 10, borderWidth: 1, borderRadius: 12, padding: 12 },
  tile: { alignItems: "center", paddingVertical: 10, paddingHorizontal: 4, gap: 6 },
  tileIcon: { width: 56, height: 56, borderRadius: 16, alignItems: "center", justifyContent: "center" },
  tileIconWrap: { width: 56, height: 56, borderRadius: 16, alignItems: "center", justifyContent: "center", overflow: "hidden" },
  tileImg: { width: 42, height: 42 },
  folderIcon: {
    width: 56,
    height: 56,
    borderRadius: 16,
    borderWidth: 1,
    padding: 6,
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 4,
    alignItems: "center",
    justifyContent: "center",
  },
  folderMiniImg: { width: 19, height: 19 },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0, 0, 0, 0.55)",
    justifyContent: "center",
    padding: 20,
  },
  folderModal: {
    borderRadius: 18,
    borderWidth: 1,
    padding: 18,
    maxHeight: "75%",
    gap: 14,
  },
  folderModalHead: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
  },
  folderGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
  },
  tileInitials: { color: "#FFFFFF", fontSize: 18, fontWeight: "700" },
  tileLabel: { fontSize: 12, fontWeight: "500", textAlign: "center", lineHeight: 16 },
  keybar: { maxHeight: 58, borderTopWidth: 1 },
});
