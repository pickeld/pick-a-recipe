package com.pickarecipe.spike.navigator

object UserAgent {
    const val BRIDGE_LEVEL = 1

    /** AGENTS.md: the stock UA, one space, `PickARecipeApp/<build> (android; bridge <N>)`. */
    fun build(stock: String, build: String, bridge: Int = BRIDGE_LEVEL): String {
        require(build.matches(Regex("[0-9]+(\\.[0-9]+)*"))) { "build must be numeric: $build" }
        return "${stock.trimEnd()} PickARecipeApp/$build (android; bridge $bridge)"
    }
}
