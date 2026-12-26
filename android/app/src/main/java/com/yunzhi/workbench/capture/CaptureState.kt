package com.yunzhi.workbench.capture

import com.yunzhi.workbench.protocol.ParsedCapture
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

data class CaptureUiState(
    val active: Boolean = false,
    val remainingS: Int = 0,
    val requestsSeen: Int = 0,
    val captured: ParsedCapture? = null,
    val captureSeq: Long = 0L,
    val message: String = "",
    val error: String? = null,
)

object CaptureStateHolder {
    private val _state = MutableStateFlow(CaptureUiState())
    val state: StateFlow<CaptureUiState> = _state.asStateFlow()

    fun update(transform: (CaptureUiState) -> CaptureUiState) {
        _state.update(transform)
    }

    fun clearCaptured() {
        _state.update { it.copy(captured = null, error = null) }
    }
}
