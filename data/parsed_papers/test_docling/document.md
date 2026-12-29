for long-term forecasting. However, recent studies [16, 21] find it a central problem for Transformer and other DNNs to generalize on varying temporal distribution and several works [15, 16, 21, 28] tailor to empower the robustness against shifted distribution. Especially, PatchTST [31] boosts Transformer to the state-of-the-art performance by channel-independence and instance normalization [41] but may lead to unaffordable computational cost when the number of series variate is large. In this paper, our proposed model supported by Koopman theory works naturally for non-stationary time series and achieves the state-of-the-art forecasting performance with remarkable model efficiency.

## 2.2 Learning Dynamics with Koopman Operator

Koopman theory [20] has emerged over decades as the dominant perspective to analyze modern dynamical systems [6]. Together with Dynamic Mode Decomposition (DMD) [38] as the leading numerical method to approximate the Koopman operator, significant advances have been accomplished in aerodynamics and fluid physics [3, 9, 30]. Recent progress made in Koopman theory is inherently incorporated with deep learning approaches in the data science era. Pilot works [29, 40, 50] leverage data-driven approaches such as Koopman Autoencoder to learn the measurement function and operator simultaneously. PCL [3] further introduces a backward procedure to improve the consistency and stability of the operator. Based on the capability of Koopman operator to advance nonlinear dynamics forward, it is also widely applied to sequence prediction. By means of Koopman spectral analysis, MDKAE [5] disentangles dominant factors underlying sequential data and is competent to forecast with specific factors. K-Forecast [24] utilizes Koopman theory to handle nonlinearity in temporal signals and propose to optimize data-dependent basis for long-term time series forecasting. By leveraging predefined measurement functions, KNF [44] learns Koopman operator and attention map to cope with time series forecasting with changing temporal distribution.

Different from previous Koopman forecasters, we design modular Koopman Predictors to tackle time-variant and time-invariant components with hierarchically learned operators, and renovate Koopman Autoencoder by removing the reconstruction loss to achieve fully predictive training.

## 3 Background

## 3.1 Koopman Theory

A discrete-time dynamical system can be formulated as xt+1 = F(xt), where xt denotes the system state and F is a vector field describing the dynamics. However, it is challenging to identify the system transition directly on the state because of nonlinearity or noisy data. Instead, Koopman theory [20] hypothesizes the state can be projected into the space of measurement function g, which can be governed and advanced forward in time by an infinite-dimensional linear operator K, such that:

<!-- formula-not-decoded -->

Koopman theory provides a bridge between finite-dimensional nonlinear dynamics and infinitedimensional linear dynamics, where spectral analysis tools can be applied to obtain in-depth analysis.

## 3.2 Dynamic Mode Decomposition

Dynamic Mode Decomposition (DMD) [38] seeks the best fitted finite-dimensional matrix K to approximate infinite-dimensional operator K by collecting the observed system state (a.k.a. snapshot). Although DMD is the standard numerical method to analyze dynamics, it only works on linear space assumptions, which can be hardly identified without prior knowledge. Therefore, eDMD [45] is proposed to avoid handcrafting measurement functions and harmonious incorporations are made with the learning approach by employing autoencoders, which yields Koopman Autoencoder (KAE). By the universal approximation theorem [13] of deep networks, KAE finds desired Koopman embedding g(xt) with learned measurement function in a data-driven approach.

## 3.3 Time Series as Dynamics

It is challenging to predict real-world time series because of inherent non-stationarity. But if we zoom in the timeline, we will find the localized time series exhibited weak stationarity. It coincides with Koopman theory to analyze large nonlinear dynamics. That is, the measurement