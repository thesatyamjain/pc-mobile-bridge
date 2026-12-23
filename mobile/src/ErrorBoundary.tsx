import React from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  state: State = { hasError: false, message: "" };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, message: error?.message || "Unexpected error" };
  }

  render() {
    if (this.state.hasError) {
      return (
        <View style={styles.box}>
          <Text style={styles.title}>Something went wrong</Text>
          <Text style={styles.msg}>{this.state.message}</Text>
          <Pressable
            onPress={() => this.setState({ hasError: false, message: "" })}
            style={styles.btn}
          >
            <Text style={styles.btnText}>Reload Screen</Text>
          </Pressable>
        </View>
      );
    }
    return this.props.children;
  }
}

const styles = StyleSheet.create({
  box: { flex: 1, justifyContent: "center", alignItems: "center", padding: 24, gap: 12 },
  title: { fontSize: 18, fontWeight: "700" },
  msg: { fontSize: 14, textAlign: "center", opacity: 0.7 },
  btn: { minHeight: 44, paddingHorizontal: 18, borderRadius: 10, backgroundColor: "#0F766E", justifyContent: "center" },
  btnText: { color: "#FFFFFF", fontWeight: "600" },
});
