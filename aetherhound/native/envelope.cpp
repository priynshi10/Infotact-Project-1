#include <cstddef>
#include <cmath>

#ifdef _WIN32
#define AH_EXPORT extern "C" __declspec(dllexport)
#else
#define AH_EXPORT extern "C"
#endif

AH_EXPORT int aetherhound_process_envelope(
    const double* input,
    double* output,
    std::size_t count,
    double attack,
    double release,
    double* current_env
) {
    if (!input || !output || !current_env) return 1;
    if (attack < 0.0 || attack > 1.0 ||
        release < 0.0 || release > 1.0) return 2;

    if (count == 0) return 0;

    double curr = *current_env;

    // Match the existing Python warm-start behaviour.
    if (curr == 0.0) {
        const std::size_t warm_count = count < 64 ? count : 64;
        double sum = 0.0;

        for (std::size_t i = 0; i < warm_count; ++i) {
            sum += std::abs(input[i]);
        }

        curr = sum / static_cast<double>(warm_count);
    }

    for (std::size_t i = 0; i < count; ++i) {
        const double value = std::abs(input[i]);

        if (value > curr) {
            curr = attack * curr + (1.0 - attack) * value;
        } else {
            curr = release * curr + (1.0 - release) * value;
        }

        output[i] = curr;
    }

    *current_env = curr;
    return 0;
}
