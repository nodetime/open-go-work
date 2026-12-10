/** Upstream channel to the control plane for the currently attached link session (notifications only). */
export interface ExecSink {
  /** Rejects when the socket is not open; callers decide whether the loss matters (the stream log keeps output). */
  notify(method: string, params: unknown): Promise<void>;
}

export type SinkProvider = () => ExecSink | undefined;
