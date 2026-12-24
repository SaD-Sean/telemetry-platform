// Standalone platform checkout without a feedback service.
export async function mount({domElement}) {
  domElement.textContent = "反馈智能体尚未启用。";
}

export async function unmount({domElement}) {
  domElement.replaceChildren();
}
