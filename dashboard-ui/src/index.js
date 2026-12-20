import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { advanceAlertCursor, dashboardEndpoints, isAlert, mergeAlerts } from "./alert-feed";
import "./styles.css";

// shadcn/ui components
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "./components/ui/card";
import { Badge } from "./components/ui/badge";
import { Alert, AlertDescription, AlertTitle } from "./components/ui/alert";
import { ButtonGroup, ButtonGroupItem } from "./components/ui/button-group";

// Lucide React icons
import {
  Activity,
  AlertTriangle,
  Globe,
  Monitor,
  Network,
  Server,
  Wifi,
  WifiOff,
  Hash,
  Terminal,
  Filter,
  SortDesc,
  RotateCcw,
  ChevronUp,
} from "lucide-react";

const endpoints = dashboardEndpoints(window.location, process.env.REACT_APP_BFF_URL);

// Utility function to format timestamps for display
function formatTimestamp(timestamp) {
  if (!timestamp) return "Unknown";

  try {
    // Ensure we have a valid date object
    let date;
    if (timestamp instanceof Date) {
      date = timestamp;
    } else if (typeof timestamp === "string" || typeof timestamp === "number") {
      date = new Date(timestamp);
    } else {
      return "Invalid timestamp";
    }

    // Check if the date is valid
    if (isNaN(date.getTime())) {
      return "Invalid timestamp";
    }

    // Format as: "14:30:25 (2 sec ago)"
    const timeString = date.toLocaleTimeString("en-US", {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });

    const now = new Date();
    const diffSeconds = Math.floor((now - date) / 1000);

    let relativeTime = "";
    if (diffSeconds < 60) {
      relativeTime = `${diffSeconds}s ago`;
    } else if (diffSeconds < 3600) {
      relativeTime = `${Math.floor(diffSeconds / 60)}m ago`;
    } else {
      relativeTime = `${Math.floor(diffSeconds / 3600)}h ago`;
    }

    return `${timeString} (${relativeTime})`;
  } catch (error) {
    console.error("Error formatting timestamp:", error, timestamp);
    return "Invalid timestamp";
  }
}

function TechnicalMetricCard({
  title,
  subtitle,
  icon: Icon,
  children,
  className = "",
  alert = false,
}) {
  return (
    <Card
      className={`metric-card tech-fade-in ${className} ${
        alert ? "border-red-500/50" : ""
      }`}
    >
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <Icon
              className={`h-5 w-5 ${alert ? "text-red-400" : "text-blue-400"}`}
            />
            <CardTitle className="text-sm font-medium text-foreground">
              {title}
            </CardTitle>
          </div>
          <Badge variant="outline" className="text-xs text-muted-foreground">
            {subtitle}
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="pt-0">{children}</CardContent>
    </Card>
  );
}

function DataPoint({ label, value, isNew = false, statusCode = null }) {
  // Color coding for HTTP status codes
  const getStatusColor = (code) => {
    if (!code) return "text-blue-400";
    const numCode = parseInt(code);
    if (numCode >= 200 && numCode < 300) return "text-green-400"; // Success
    if (numCode >= 300 && numCode < 400) return "text-yellow-400"; // Redirect
    if (numCode >= 400 && numCode < 500) return "text-orange-400"; // Client Error
    if (numCode >= 500) return "text-red-400"; // Server Error
    return "text-blue-400";
  };

  const getBorderColor = (code) => {
    if (!code) return "border-blue-400";
    const numCode = parseInt(code);
    if (numCode >= 200 && numCode < 300) return "border-green-400";
    if (numCode >= 300 && numCode < 400) return "border-yellow-400";
    if (numCode >= 400 && numCode < 500) return "border-orange-400";
    if (numCode >= 500) return "border-red-400";
    return "border-blue-400";
  };

  return (
    <div
      className={`flex items-center justify-between py-2 px-3 rounded-md transition-all duration-200 min-w-0 ${
        isNew
          ? `bg-blue-500/20 border-l-2 ${getBorderColor(statusCode)}`
          : "hover:bg-blue-500/5"
      }`}
    >
      <span className="metric-label flex-1 min-w-0 mr-2">{label}</span>
      <span
        className={`metric-value flex-shrink-0 ${getStatusColor(statusCode)}`}
      >
        {value}
      </span>
    </div>
  );
}

function ConnectionStatus({ status }) {
  const isConnected = status === "Connected";
  return (
    <div className="connection-indicator" role="status">
      {isConnected ? (
        <Wifi className="h-4 w-4 text-green-400" />
      ) : (
        <WifiOff className="h-4 w-4 text-red-400" />
      )}
      <span className={isConnected ? "text-green-400" : "text-red-400"}>
        WebSocket: {status}
      </span>
      {isConnected && <div className="pulse-dot" />}
    </div>
  );
}

function AlertFilter({
  alertLimit,
  onLimitChange,
  totalAlerts,
  onClearAlerts,
}) {
  const limits = [10, 25, 50, 100];

  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center space-x-4">
        <div className="flex items-center space-x-2">
          <Filter className="h-4 w-4 text-blue-400" />
          <span className="text-sm text-muted-foreground">Show:</span>
        </div>
        <ButtonGroup>
          {limits.map((limit) => (
            <ButtonGroupItem
              key={limit}
              active={alertLimit === limit}
              aria-pressed={alertLimit === limit}
              onClick={() => onLimitChange(limit)}
            >
              {limit}
            </ButtonGroupItem>
          ))}
        </ButtonGroup>
      </div>

      <div className="flex items-center space-x-4">
        <div className="flex items-center space-x-2">
          <SortDesc className="h-4 w-4 text-blue-400" />
          <span className="text-xs text-muted-foreground">
            Showing {Math.min(alertLimit, totalAlerts)} of {totalAlerts}
          </span>
        </div>
        {totalAlerts > 0 && (
          <button
            onClick={onClearAlerts}
            className="flex items-center space-x-1 text-xs text-red-400 hover:text-red-300 transition-colors"
          >
            <RotateCcw className="h-3 w-3" />
            <span>Dismiss for this visit</span>
          </button>
        )}
      </div>
    </div>
  );
}

function RedisBloomViewer() {
  const [redisData, setRedisData] = useState({
    endpointFrequency: {},
    statusCodes: {},
    serviceCalls: [],
    systemFingerprints: [],
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [detector, setDetector] = useState(null);

  useEffect(() => {
    let active = true;
    let pollTimer;
    let request;
    const fetchRedisData = async () => {
      request = new AbortController();
      const timeout = setTimeout(() => request.abort(), 5000);
      try {
        const response = await fetch(endpoints.metrics, { signal: request.signal });
        const data = await response.json();
        if (!active) return;
        setDetector(data.detector ?? null);
        setError(response.ok ? null : "The backend could not read metrics.");
        if (response.ok) setRedisData(data);
      } catch {
        if (active) {
          setDetector(null);
          setError("The metrics request failed.");
        }
      } finally {
        clearTimeout(timeout);
        if (active) {
          setLoading(false);
          pollTimer = setTimeout(fetchRedisData, 5000);
        }
      }
    };

    fetchRedisData();
    return () => {
      active = false;
      clearTimeout(pollTimer);
      request.abort();
    };
  }, []);

  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-[300px]">
        <div className="flex items-center space-x-3">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-400"></div>
          <span className="text-muted-foreground">
            Initializing data streams...
          </span>
        </div>
      </div>
    );
  }

  const detectorLabels = {
    warming_up: `Warming up (${detector?.cleanWindows}/${detector?.targetWindows} clean windows)`,
    idle: "Idle (waiting for traffic)",
    stale: "Stale (no recent traffic windows)",
    active: "Active (processing traffic windows)",
  };
  const detectorStatus = (
    <p role="status" className="col-span-full text-sm text-muted-foreground">
      Detector: {detectorLabels[detector?.state] ?? "Unavailable"}
    </p>
  );

  if (error) {
    return (
      <div className="space-y-2">
        {detectorStatus}
        <Alert variant="destructive">
          <AlertTriangle className="h-4 w-4" />
          <AlertTitle>Metrics unavailable</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      </div>
    );
  }

  const sourceStatus = {
    baseline: "Collecting baseline",
    published: "Receiving metrics",
    idle: "No new requests",
    empty: "No series returned",
    reset: "Rebuilding the baseline",
    provider_error: "Provider unavailable",
    redis_error: "Redis write failed",
    unavailable: "Source status unavailable",
  };

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-2 gap-6">
      {detectorStatus}
      {redisData.sourceHealth && (
        <p role="status" className="col-span-full text-sm text-muted-foreground">
          Prometheus: {sourceStatus[redisData.sourceHealth] ?? sourceStatus.unavailable}
        </p>
      )}
      {/* Endpoint Frequency */}
      <TechnicalMetricCard
        title="Endpoint Frequency"
        subtitle="Count-Min Sketch"
        icon={Globe}
      >
        <div className="scroll-container scroll-fade-both border border-blue-500/10 rounded-md bg-slate-950/30">
          <div className="scroll-content max-h-64 tech-scrollbar-dense space-y-1 p-2">
            {Object.entries(redisData.endpointFrequency).length > 0
              ? Object.entries(redisData.endpointFrequency).map(
                  ([endpoint, count]) => (
                    <DataPoint key={endpoint} label={endpoint} value={count} />
                  )
                )
              : (
                  <p className="p-2 text-sm text-muted-foreground">No endpoint counts yet</p>
                )}
          </div>
        </div>
      </TechnicalMetricCard>

      {/* Status Codes */}
      <TechnicalMetricCard
        title="HTTP Status Codes"
        subtitle="Count-Min Sketch"
        icon={Server}
      >
        <div className="scroll-container scroll-fade-both border border-blue-500/10 rounded-md bg-slate-950/30">
          <div className="scroll-content max-h-64 tech-scrollbar-dense space-y-1 p-2">
            {Object.entries(redisData.statusCodes).length > 0
              ? Object.entries(redisData.statusCodes).map(([code, count]) => (
                  <DataPoint
                    key={code}
                    label={`HTTP ${code}`}
                    value={count}
                    statusCode={code}
                    isNew={["500", "502", "503"].includes(code)}
                  />
                ))
              : (
                  <p className="p-2 text-sm text-muted-foreground">No status counts yet</p>
                )}
          </div>
        </div>
      </TechnicalMetricCard>

      {/* Service Calls */}
      <TechnicalMetricCard
        title="Service Calls"
        subtitle="Cuckoo Filter"
        icon={Network}
      >
        <div className="scroll-container scroll-fade-both border border-blue-500/10 rounded-md bg-slate-950/30">
          <div className="scroll-content max-h-64 tech-scrollbar space-y-2 p-2">
            {redisData.serviceCalls?.length > 0
              ? redisData.serviceCalls.map((call, index) => (
                  <div key={index} className="data-point">
                    {call}
                  </div>
                ))
              : (
                  <p className="p-2 text-sm text-muted-foreground">
                    {redisData.serviceCalls === null ? "Service topology unavailable" : "No service calls yet"}
                  </p>
                )}
          </div>
        </div>
      </TechnicalMetricCard>

      {/* System Fingerprints */}
      <TechnicalMetricCard
        title="System Fingerprints"
        subtitle="Stream Data"
        icon={Monitor}
      >
        <div className="scroll-container scroll-fade-both border border-blue-500/10 rounded-md bg-slate-950/30">
          <div className="scroll-content max-h-64 tech-scrollbar space-y-2 p-2">
            {redisData.systemFingerprints.length > 0
              ? redisData.systemFingerprints.map((fp) => (
                  <div
                    key={fp.streamId}
                    className="p-2 rounded-md bg-slate-800/50 border border-blue-500/20"
                  >
                    <div className="flex items-center justify-between mb-1">
                      <span className="text-xs text-blue-400 font-mono">
                        {formatTimestamp(fp.timestamp)}
                      </span>
                      <Hash className="h-3 w-3 text-muted-foreground" />
                    </div>
                    <div className="data-stream-fingerprint text-green-400">
                      {fp.data}
                    </div>
                  </div>
                ))
              : (
                  <p className="p-2 text-sm text-muted-foreground">No fingerprints yet</p>
                )}
          </div>
        </div>
      </TechnicalMetricCard>
    </div>
  );
}

function ScrollToTop() {
  const [isVisible, setIsVisible] = useState(false);

  useEffect(() => {
    const toggleVisibility = () => {
      if (window.pageYOffset > 300) {
        setIsVisible(true);
      } else {
        setIsVisible(false);
      }
    };

    window.addEventListener("scroll", toggleVisibility);
    return () => window.removeEventListener("scroll", toggleVisibility);
  }, []);

  const scrollToTop = () => {
    window.scrollTo({
      top: 0,
      behavior: "smooth",
    });
  };

  if (!isVisible) return null;

  return (
    <button
      onClick={scrollToTop}
      className="fixed bottom-8 right-8 z-50 p-3 rounded-full bg-gradient-to-r from-blue-500/80 to-purple-500/80 hover:from-blue-400/90 hover:to-purple-400/90 text-white shadow-lg hover:shadow-xl transition-all duration-300 backdrop-blur-sm border border-blue-400/30 group"
      aria-label="Scroll to top"
    >
      <ChevronUp className="h-5 w-5 group-hover:scale-110 transition-transform duration-200" />
    </button>
  );
}

function App() {
  const [logs, setLogs] = useState([]);
  const [alertLimit, setAlertLimit] = useState(25);
  const [connectionStatus, setConnectionStatus] = useState("Connecting...");
  const [historyStatus, setHistoryStatus] = useState("loading");
  const dismissalRevision = useRef(0);

  useEffect(() => {
    let historyRequest;
    let loadedSnapshot = false;
    let historySynchronized = false;
    let cursor = null;
    let liveCursor = null;
    let socket;
    let reconnectTimer;
    let reconnectDelay = 1000;

    const loadHistory = async () => {
      historyRequest?.abort();
      historySynchronized = false;
      const controller = new AbortController();
      historyRequest = controller;
      const revisionAtRequest = dismissalRevision.current;
      const url = new URL(endpoints.history);
      if (loadedSnapshot && cursor) url.searchParams.set("after", cursor);
      try {
        const response = await fetch(url.href, { signal: controller.signal });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const alerts = await response.json();
        if (!Array.isArray(alerts)) throw new Error("Invalid alert history");
        if (controller.signal.aborted) return;
        loadedSnapshot = true;
        cursor = advanceAlertCursor(liveCursor, alerts);
        liveCursor = cursor;
        historySynchronized = true;
        if (revisionAtRequest === dismissalRevision.current) {
          setLogs((previous) => mergeAlerts(previous, alerts));
        }
        setHistoryStatus("loaded");
      } catch {
        if (!controller.signal.aborted) setHistoryStatus("unavailable");
      }
    };

    const connect = () => {
      socket = new WebSocket(endpoints.websocket);
      socket.onopen = () => {
        reconnectDelay = 1000;
        setConnectionStatus("Connected");
        loadHistory();
      };
      socket.onmessage = (event) => {
        try {
          const alert = JSON.parse(event.data);
          if (!isAlert(alert)) return;
          liveCursor = advanceAlertCursor(liveCursor, [alert]);
          if (historySynchronized) cursor = liveCursor;
          setLogs((previous) => mergeAlerts([alert], previous));
        } catch {
          console.warn("Ignored malformed alert frame");
        }
      };
      socket.onclose = () => {
        historySynchronized = false;
        setConnectionStatus("Reconnecting...");
        if (!historyRequest) loadHistory();
        reconnectTimer = setTimeout(connect, reconnectDelay);
        reconnectDelay = Math.min(reconnectDelay * 2, 10000);
      };
    };
    connect();

    return () => {
      clearTimeout(reconnectTimer);
      historyRequest?.abort();
      socket.onopen = socket.onmessage = socket.onclose = null;
      socket.close();
    };
  }, []);

  const handleClearAlerts = () => {
    dismissalRevision.current += 1;
    setLogs([]);
  };

  // Get filtered alerts based on current limit
  const displayedAlerts = logs.slice(0, alertLimit);

  return (
    <div className="min-h-screen tech-bg-primary tech-grid-bg">
      <div className="container mx-auto p-6 space-y-6">
        {/* Header */}
        <div className="tech-bg-card rounded-lg p-6 border border-blue-500/20">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center space-x-4">
              <div className="flex items-center space-x-2">
                <Terminal className="h-8 w-8 text-blue-400" />
                <h1 className="text-3xl font-bold bg-gradient-to-r from-blue-400 to-purple-400 bg-clip-text text-transparent">
                  AI Anomaly Detection Dashboard
                </h1>
              </div>
            </div>
            <ConnectionStatus status={connectionStatus} />
          </div>
        </div>

        {/* Alerts Section */}
        <Card className="tech-bg-card border-blue-500/20">
          <CardHeader>
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center space-x-2">
                <Activity className="h-5 w-5 text-orange-400" />
                <CardTitle>Recent Alerts</CardTitle>
              </div>
              <Badge variant="outline">{logs.length} alerts</Badge>
            </div>
            <AlertFilter
              alertLimit={alertLimit}
              onLimitChange={setAlertLimit}
              totalAlerts={logs.length}
              onClearAlerts={handleClearAlerts}
            />
          </CardHeader>
          <CardContent>
            {historyStatus === "unavailable" && (
              <p role="status" className="mb-2 text-sm text-orange-400">
                Alert history unavailable
              </p>
            )}
            {displayedAlerts.length > 0 ? (
              <div className="scroll-container scroll-fade-both">
                <div className="scroll-content max-h-64 tech-scrollbar space-y-2">
                  {displayedAlerts.map((log) => (
                    <Alert
                      key={log.id}
                      variant="destructive"
                      className="alert-critical"
                    >
                      <AlertTriangle className="h-4 w-4" />
                      <AlertTitle className="text-sm">
                        {formatTimestamp(log.timestamp)}
                        {log.kind === "rule" && " · Rule alert"}
                        {log.kind === "model" && " · Model alert"}
                        {typeof log.source === "string" && ` · Source: ${log.source}`}
                        {typeof log.service === "string" && ` · Service: ${log.service}`}
                      </AlertTitle>
                      <AlertDescription className="text-xs">
                        {log.message}
                      </AlertDescription>
                    </Alert>
                  ))}
                </div>
              </div>
            ) : (
              <div className="text-center py-8 text-muted-foreground">
                <p>
                  {historyStatus === "loading" ? "Loading alert history…" : "No alerts to display"}
                </p>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Redis Data Viewer */}
        <RedisBloomViewer />
      </div>

      {/* Scroll to Top Button */}
      <ScrollToTop />
    </div>
  );
}

const root = createRoot(document.getElementById("root"));
root.render(<App />);
