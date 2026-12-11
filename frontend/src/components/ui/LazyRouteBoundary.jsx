import { Component } from "react";
import Button from "./Button";
import { ErrorState } from "./StatusStates";

/**
 * Error boundary for React.lazy route and heavy component boundaries.
 * Recovers cleanly if a dynamic chunk fails to load (e.g. transient offline
 * state or stale deployment hash) without crashing the outer app shell.
 */
export default class LazyRouteBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  handleRetry = () => {
    this.setState({ hasError: false, error: null });
    if (typeof this.props.onRetry === "function") {
      this.props.onRetry();
    }
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="py-8">
          <ErrorState
            title="Unable to load this section"
            message="A page module could not be loaded. Check your connection and try again."
            onRetry={this.handleRetry}
          />
          <div className="mt-4 flex justify-center gap-3">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => window.location.reload()}
            >
              Reload application
            </Button>
            <Button to="/" variant="secondary" size="sm">
              Back to home
            </Button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
