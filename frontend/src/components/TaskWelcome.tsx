export function TaskWelcome({ visible }: { visible: boolean }) {
  return <div className={`new-task-section ${visible ? '' : 'is-hidden'}`} inert={!visible} aria-hidden={!visible}>
    <div className="new-task-section-inner">
      <header className="task-welcome">
        <h1>What would you like to discover?</h1>
      </header>
    </div>
  </div>;
}
