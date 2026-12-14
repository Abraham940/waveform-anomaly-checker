// Top-level testbench: mini_pipe + imem_model, dumps a VCD.
//
//   vvp sim.vvp +vcd=out.vcd +cycles=3000

`timescale 1ns/1ps

module tb;
    reg clk   = 1'b0;
    reg rst_n = 1'b0;
    always #5 clk = ~clk;                 // 100 MHz

    wire        imem_valid, imem_ready, imem_rvalid;
    wire [11:0] imem_addr, pc;
    wire [15:0] imem_rdata, wb_data, retired;
    wire        stall, wb_valid;

    mini_pipe #(.AW(12)) dut (
        .clk(clk), .rst_n(rst_n),
        .imem_valid(imem_valid), .imem_ready(imem_ready), .imem_addr(imem_addr),
        .imem_rvalid(imem_rvalid), .imem_rdata(imem_rdata),
        .stall(stall), .pc(pc), .wb_valid(wb_valid), .wb_data(wb_data),
        .retired(retired)
    );

    imem_model #(.AW(12)) mem (
        .clk(clk), .rst_n(rst_n),
        .valid(imem_valid), .ready(imem_ready), .addr(imem_addr),
        .rvalid(imem_rvalid), .rdata(imem_rdata)
    );

    reg [8*256-1:0] vcd_file;
    integer         cycles;

    initial begin
        if (!$value$plusargs("vcd=%s", vcd_file)) vcd_file = "sim.vcd";
        if (!$value$plusargs("cycles=%d", cycles)) cycles = 3000;
        $dumpfile(vcd_file);
        $dumpvars(0, tb);

        repeat (4) @(posedge clk);
        rst_n <= 1'b1;
        repeat (cycles) @(posedge clk);
        $display("tb: retired %0d instructions in %0d cycles", retired, cycles);
        $finish;
    end
endmodule
