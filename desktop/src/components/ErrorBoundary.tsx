import { Component, type ReactNode } from "react";
import { Button } from "./geist/Button";

interface Props {
  children: ReactNode;
}

interface State {
  message: string | null;
}

/** Keep a render error from blanking the window; borrowed from Rattil's Guard. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { message: null };

  static getDerivedStateFromError(error: unknown): State {
    const message = error instanceof Error && error.message ? error.message : "This screen could not be shown.";
    return { message };
  }

  render() {
    if (!this.state.message) {
      return this.props.children;
    }
    return (
      <div className="canvas-body">
        <section className="first-run" role="alert">
          <p className="first-run-kicker">Something went wrong</p>
          <h1>This screen could not be shown</h1>
          <p className="muted">{this.state.message}</p>
          <div className="actions first-run-actions">
            <Button variant="primary" onClick={() => this.setState({ message: null })}>
              Try again
            </Button>
          </div>
        </section>
      </div>
    );
  }
}
