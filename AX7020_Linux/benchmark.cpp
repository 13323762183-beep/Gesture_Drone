// Network-only board benchmark. Does not access the camera or control motors.
#include <opencv2/core.hpp>
#include <opencv2/dnn.hpp>
#include <algorithm>
#include <chrono>
#include <iostream>
#include <stdexcept>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 4) {
        std::cerr << "usage: inference_bench model.onnx input_size threads\n";
        return 2;
    }
    try {
        const int size = std::stoi(argv[2]), threads = std::stoi(argv[3]);
        if ((size != 192 && size != 224) || threads < 1 || threads > 2)
            throw std::runtime_error("Use size 192/224 and threads 1/2");
        cv::setNumThreads(threads);
        auto net = cv::dnn::readNet(argv[1]);
        net.setPreferableBackend(cv::dnn::DNN_BACKEND_OPENCV);
        net.setPreferableTarget(cv::dnn::DNN_TARGET_CPU);
        const int dims[] = {1, size, size, 3};
        cv::Mat input(4, dims, CV_32F, cv::Scalar(0));
        std::vector<double> timings;
        std::vector<cv::Mat> outputs;
        for (int i = 0; i < 8; ++i) {
            auto start = std::chrono::steady_clock::now();
            net.setInput(input);
            net.forward(outputs, net.getUnconnectedOutLayersNames());
            auto end = std::chrono::steady_clock::now();
            if (outputs.empty()) throw std::runtime_error("No model output");
            for (const auto& output : outputs)
                if (!cv::checkRange(output)) throw std::runtime_error("Nonfinite output");
            if (i >= 3) timings.push_back(std::chrono::duration<double,std::milli>(end-start).count());
        }
        std::sort(timings.begin(),timings.end());
        std::cout << "OpenCV=" << CV_VERSION << " threads=" << threads
                  << " median_ms=" << timings[timings.size()/2] << '\n';
        for (const auto& output : outputs) {
            std::cout << "shape=";
            for (int i=0; i<output.dims; ++i) std::cout << output.size[i] << ',';
            const float* values = output.ptr<float>();
            std::cout << " first_values=";
            for (size_t i=0; i<std::min<size_t>(4,output.total()); ++i) std::cout << values[i] << ',';
            std::cout << '\n';
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
    return 0;
}
